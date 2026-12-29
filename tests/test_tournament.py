import asyncio
import csv
import json
from pathlib import Path

import chess.pgn
import httpx
import pytest
from filelock import FileLock, Timeout

from chess_eval.cli import preview, run
from chess_eval.config import Tournament
from chess_eval.gateway import UnavailableError
from chess_eval.tournament import prepare, run_games


@pytest.fixture
def rules():
    return Tournament.load(Path("config/demo.toml")).model_copy(update={"max_plies": 6})


def test_plan_needs_no_keys_and_counts_all_attempts(capsys, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    preview(Tournament.load(Path("config/frontier.toml")))
    assert "126 games | at most 20160 model requests" in capsys.readouterr().out


def test_preflight_before_starting_paid_run(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(UnavailableError, match="OPENROUTER_API_KEY"):
        run(Tournament.load(Path("config/frontier.toml")), tmp_path / "models", False)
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
        raise UnavailableError("provider offline")

    monkeypatch.setattr("chess_eval.gateway.Gateway.query", unavailable)
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    rules = Tournament.load(Path("config/frontier.toml"))
    monkeypatch.setattr("chess_eval.tournament.revisions", lambda rules: {})
    _, saved = prepare(rules, tmp_path / "run", False)
    with pytest.raises(UnavailableError):
        asyncio.run(run_games(rules, tmp_path / "run", saved))
    assert not saved
    assert not list((tmp_path / "run").glob("game-*.json"))


def test_frontier_protocol():
    rules = Tournament.load(Path("config/frontier.toml"))
    assert len(rules.hosted) == len(rules.players) == 7
    assert len({p.revision for p in rules.hosted if p.revision}) == len(rules.players)
    assert rules.reasoning_effort == "high" and rules.temperature is None
    assert rules.attempts == 1 and rules.max_tokens >= 8192
    pair = [player.name for player in rules.hosted[:2]]
    assert rules.select(pair, "Sicilian").game_count == 2
    with pytest.raises(ValueError, match="two different"):
        rules.select([pair[0], pair[0]], None)
    with pytest.raises(ValueError, match="Unknown opening"):
        rules.select(None, "Unknown")


def test_hosted_pause_and_resume_without_duplicate_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    original = Tournament.load(Path("config/frontier.toml"))
    pair = [p.name for p in original.hosted[:2]]
    rules = original.select(pair, "Sicilian").model_copy(
        update={"max_plies": 2, "requests_per_minute": 6000}
    )
    revisions = {p.model: p.revision for p in rules.hosted}
    monkeypatch.setattr("chess_eval.tournament.revisions", lambda rules: revisions.copy())
    sent = []

    async def send(self, request, **kwargs):
        payload = json.loads(request.content)
        model = payload["model"]
        sent.append(model)
        white = "White to move" in payload["messages"][1]["content"]
        return httpx.Response(
            200,
            request=request,
            json={
                "model": model,
                "provider": "Test host",
                "choices": [
                    {
                        "message": {
                            "content": "d2d4" if white else "c5d4",
                            "reasoning": "private trace",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "total_tokens": 50,
                    "completion_tokens_details": {"reasoning_tokens": 14},
                    "cost": 0.0123,
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    directory = tmp_path / "match"
    with pytest.raises(UnavailableError, match="Request limit"):
        run(rules, directory, False, max_requests=1)
    journal = directory / "pending-0001.jsonl"
    assert journal.is_file() and len(sent) == 1
    assert not list(directory.glob("game-*.json"))
    first, second = [p.model for p in rules.hosted]
    revision = revisions[first]
    revisions[first] = "changed"
    with pytest.raises(ValueError, match="revisions changed"):
        run(rules, directory, True)
    revisions[first] = revision
    run(rules, directory, True, max_requests=3)
    assert sent == [first, second, second, first]
    assert not journal.exists()
    record = (directory / "game-0001.json").read_text(encoding="utf8")
    assert "private trace" not in record
    assert json.loads(record)["attempts"][0]["trace"]["provider"] == "Test host"
    with (directory / "standings.csv").open(encoding="utf8") as stream:
        for row in csv.DictReader(stream):
            assert int(row["reasoning_tokens"]) == 28
            assert float(row["cost_usd"]) == pytest.approx(0.0246)
    monkeypatch.delenv("OPENROUTER_API_KEY")
    run(rules, directory, True)
    assert len(sent) == 4


def test_invalid_request_limit(tmp_path, rules):
    with pytest.raises(ValueError, match="positive"):
        run(rules, tmp_path / "run", False, max_requests=0)
