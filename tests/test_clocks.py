import asyncio
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

import chess
import chess.pgn
import httpx
import pytest

from chess_eval.cli import preview
from chess_eval.config import Tournament, schedule
from chess_eval.game import Arbiter, Attempt, play, replay
from chess_eval.gateway import Gateway, Reply, Trace, UnavailableError
from chess_eval.report import frames
from chess_eval.scores import standings


def cup():
    return Tournament.load(Path("config/bullet.toml"))


def test_bullet_plan_and_override(capsys):
    rules = cup()
    preview(rules)
    output = capsys.readouterr().out
    assert "6 games | at most 240 model requests" in output
    assert "bullet (1+0)" in output and "$5.00" in output
    preview(rules.select(None, None, "rapid"))
    assert "rapid (10+5)" in capsys.readouterr().out


def scripted_game(rules, replies):
    fixture = schedule(rules)[0]
    responses = iter(replies)

    async def respond(board, attempt):
        return next(responses)

    return asyncio.run(play(rules, fixture, {p.name: respond for p in rules.players}))


@pytest.mark.parametrize("latency", [60000, 65500])
def test_late_move_never_reaches_board(latency):
    rules = cup()
    game = scripted_game(rules, [Reply("e2e4", request_ms=latency)])
    assert (game.result, game.reason) == ("0-1", "time")
    assert game.attempts[0].elapsed_ms == latency
    assert not replay(rules, game.fixture, game).move_stack
    assert standings(rules, [game])[-1].time_losses == 1
    (start,) = frames(rules, game, chess.pgn.Game())
    assert start["white"] == 0 and start["black"] == 60000


def test_timeout_draw_against_lone_king():
    rules = cup()
    arbiter = Arbiter(rules, schedule(rules)[0])
    arbiter.board = chess.Board("8/1P6/8/8/8/8/6k1/4K3 w - - 0 1")
    game = arbiter.accept(
        Attempt(player=arbiter.player, uci="b7b8q", elapsed_ms=60000, trace=Trace())
    )
    assert game is not None
    assert (game.result, game.reason) == ("1/2-1/2", "time_insufficient_material")


def test_clock_charges_retries_and_awards_one_increment():
    rules = cup().model_copy(update={"mode": "blitz", "attempts": 2})
    game = scripted_game(
        rules,
        [
            Reply("invalid", request_ms=4000),
            Reply("e2e4", request_ms=1500),
            Reply("e7e5", request_ms=180000),
        ],
    )
    notation = chess.pgn.Game.from_board(replay(rules, game.fixture, game))
    start, end = frames(rules, game, notation)
    assert start["white"] == start["black"] == 180000
    assert end["white"] == 176500 and end["black"] == 0
    assert end["ms"] == 5500 and end["san"] == "e4"
    parsed = chess.pgn.read_game(StringIO(str(notation)))
    assert parsed is not None
    node = parsed.next()
    assert node is not None
    assert node.clock() == 176.5 and node.emt() == 5.5


def test_budget_checked_before_hosted_request(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    rules = cup()
    gateway = Gateway(rules, Mock(spec=httpx.AsyncClient))
    with pytest.raises(UnavailableError, match="without hosted cost"):
        gateway.account(Trace())
    gateway.account(Trace(cost_usd=5.0))
    with pytest.raises(UnavailableError, match="spending limit"):
        asyncio.run(gateway.query(rules.hosted[0], chess.Board(), 1))
