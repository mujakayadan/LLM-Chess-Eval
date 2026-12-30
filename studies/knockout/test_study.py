"""Offline protocol tests. No API key or engine required."""

import asyncio
import json
from pathlib import Path
from zipfile import ZipFile

import chess
import chess.pgn
import httpx
import provider
import pytest
from modes import MODE, ModeClient, positions, tasks
from protocol import HERE, LIMIT, field, resolve, rules_for
from provider import LegalClient, Session, decode
from run import game_at

from chess_eval.config import schedule
from chess_eval.game import Game, replay
from chess_eval.gateway import UnavailableError, prompt
from chess_eval.tournament import Manifest


def test_published_games_match_replays():
    matches = [f"r{r}-m{m}" for r in range(1, 5) for m in range(1, (16 >> r) + 1)]
    count = 0
    with (
        ZipFile(HERE / "replays.zip") as bundle,
        (HERE / "games.pgn").open(encoding="utf-8") as pgn,
    ):
        index = bundle.read("results/knockout/index.html").decode()
        for event in [*matches, "league", "play-open", "play-legal", "play-five"]:
            root = f"results/knockout/{event}"
            assert f'href="{event}/index.html"' in index
            assert bundle.read(f"{root}/index.html")
            rules = Manifest.model_validate_json(bundle.read(f"{root}/manifest.json")).rules
            for fixture in schedule(rules):
                record = bundle.read(f"{root}/game-{fixture.number:04}.json")
                game = Game.model_validate_json(record)
                board = replay(rules, fixture, game)
                parsed = chess.pgn.read_game(pgn)
                assert parsed and not parsed.errors
                assert parsed.headers["White"] == fixture.white
                assert parsed.headers["Black"] == fixture.black
                assert parsed.headers["Result"] == game.result
                assert list(parsed.mainline_moves()) == board.move_stack
                count += 1
        assert count == 48
        assert chess.pgn.read_game(pgn) is None


def test_protocol():
    players = field()
    assert len(players) == 16
    assert len({p.name for p in players}) == 16
    assert len(tasks(2)) == len(set(tasks(2))) == 96
    for index in range(5):
        rules = rules_for(players[:2], index, "Test")
        a, b = schedule(rules)
        assert a.opening == b.opening
        assert (a.white, a.black) == (b.black, b.white)
        assert a.opening.board().turn == chess.WHITE
        assert rules.mode == "untimed" and rules.show_legal_moves


@pytest.mark.parametrize(
    ("first", "second", "values", "side", "criterion"),
    [
        ("0-1", "1/2-1/2", [(2000, 500), (0, -500)], 1, "points"),
        ("1-0", "1-0", [(1200, 10), (1000, 30)], 0, "expected score"),
        ("1/2-1/2", "1/2-1/2", [(1000, 2), (1000, 20)], 1, "centipawns"),
        ("0-1", "0-1", [(0, -100000), (0, -100000)], 0, "draw order"),
    ],
)
def test_tiebreak(first, second, values, side, criterion):
    players = field()[:2]
    games = [
        Game(fixture=f, result=result, reason="test", attempts=[])
        for f, result in zip(schedule(rules_for(players, 0, "Test")), (first, second), strict=True)
    ]
    result = resolve(games, values)
    assert (result["winner"], result["criterion"]) == (players[side].name, criterion)


def test_candidates():
    board = positions()[0]
    moves = sorted(m.uci() for m in board.legal_moves)

    async def check():
        async with ModeClient({board.fen(): moves[:5]}) as client:
            for mode, expected in [("open", None), ("legal", moves), ("five", moves[:5])]:
                MODE.set(mode)
                payload = {"messages": [{}, {"content": prompt(board, 1, True)}]}
                request = client.build_request("POST", "https://example.com", json=payload)
                data = json.loads(request.content)
                schema = data["response_format"]["json_schema"]["schema"]
                assert schema["properties"]["move"].get("enum") == expected
                text = data["messages"][1]["content"]
                assert ("Legal moves: " in text) == bool(expected)
                if expected:
                    assert text.split("Legal moves: ")[1].split() == expected
        assert decode('{"move":"a2a4","extra":1}') == ""
        assert decode("not json") == ""

    asyncio.run(check())


def test_journal_and_budget(tmp_path: Path, monkeypatch):
    players = field()[:2]
    rules = rules_for(players, 0, "Test").model_copy(update={"max_plies": 1})
    fixture = schedule(rules)[0]
    monkeypatch.setattr(provider, "OUTPUT", tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-only")
    calls = []

    def transport(request):
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"usage": 0, "limit_remaining": LIMIT}})
        if request.url.path.endswith("/credits"):
            return httpx.Response(200, json={"data": {"total_credits": LIMIT, "total_usage": 0}})
        calls.append(request.method)
        move = next(iter(fixture.opening.board().legal_moves)).uci()
        return httpx.Response(
            200,
            json={
                "usage": {"total_tokens": 50, "cost": 0.001},
                "choices": [
                    {"message": {"content": json.dumps({"move": move})}, "finish_reason": "stop"}
                ],
            },
        )

    async def check():
        async with LegalClient(transport=httpx.MockTransport(transport)) as client:
            session = Session(client, rules, players)
            await session.begin()
            g = await game_at(session, tmp_path, rules, fixture)
            assert replay(rules, fixture, g).ply() == len(fixture.opening.moves) + 1
            assert await game_at(session, tmp_path, rules, fixture) == g
            assert session.spent == 0.001
            session.spent = LIMIT - 0.001
            with pytest.raises(UnavailableError):
                await session.choose(fixture.white)(fixture.opening.board(), 1)
            assert calls == ["POST"]

    asyncio.run(check())
