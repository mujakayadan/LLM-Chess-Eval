import asyncio
import csv
import json
from pathlib import Path

import chess.pgn
import pytest
from filelock import FileLock, Timeout

from chess_eval.cli import preview, run
from chess_eval.config import Tournament
from chess_eval.gateway import Unavailable
from chess_eval.tournament import prepare, run_games


@pytest.fixture
def rules():
    return Tournament.load(Path("config/demo.toml")).model_copy(update={"max_plies": 6})


def test_plan_needs_no_keys_and_counts_all_attempts(capsys, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    preview(Tournament.load(Path("config/models.toml")))
    assert "6 games | at most 800 model requests" in capsys.readouterr().out


def test_preflight_before_starting_paid_run(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(Unavailable, match="OPENROUTER_API_KEY"):
        run(Tournament.load(Path("config/models.toml")), tmp_path / "models", False)
    assert not (tmp_path / "models").exists()


def test_run_exports_round_trip_and_resume(rules, tmp_path):
    directory = tmp_path / "demo"
    run(rules, directory, False)
    with (directory / "games.pgn").open(encoding="utf-8") as stream:
        games = list(iter(lambda: chess.pgn.read_game(stream), None))
    assert len(games) == rules.game_count
    assert all(not game.errors for game in games)
    assert games[0].headers["White"] == "Greedy"
    assert len(list(games[0].mainline_moves())) == 11
    html = (directory / "index.html").read_text(encoding="utf-8")
    assert "/*data*/" not in html and "piece-K" in html
    with (directory / "standings.csv").open(encoding="utf-8") as stream:
        assert sum(float(row["points"]) for row in csv.DictReader(stream)) == rules.game_count
    with pytest.raises(FileExistsError):
        run(rules, directory, False)
    with pytest.raises(ValueError, match="changed"):
        prepare(rules.model_copy(update={"seed": 7}), directory, True)
    saved = directory / "game-0001.json"
    original = saved.stat().st_mtime_ns
    missing = directory / "game-0002.json"
    record = json.loads(missing.read_bytes())
    missing.unlink()
    run(rules, directory, True)
    assert saved.stat().st_mtime_ns == original
    assert [a["uci"] for a in record["attempts"]] == [
        a["uci"] for a in json.loads(missing.read_bytes())["attempts"]
    ]
    record["result"] = "0-1"
    missing.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="disagrees"):
        prepare(rules, directory, True)


def test_resume_rejects_concurrent_writer(tmp_path, rules):
    with FileLock(tmp_path / ".demo.lock"), pytest.raises(Timeout):
        run(rules, tmp_path / "demo", False)


def test_failure_leaves_no_scored_game(tmp_path, monkeypatch):
    async def unavailable(*args):
        raise Unavailable("provider offline")

    monkeypatch.setattr("chess_eval.gateway.Gateway.query", unavailable)
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    rules = Tournament.load(Path("config/models.toml"))
    _, saved = prepare(rules, tmp_path / "run", False)
    with pytest.raises(Unavailable):
        asyncio.run(run_games(rules, tmp_path / "run", saved))
    assert not saved
    assert not list((tmp_path / "run").glob("game-*.json"))
