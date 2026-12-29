import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import chess
import chess.engine
import httpx
import pytest

from chess_eval.config import Model, Stockfish, Tournament, schedule
from chess_eval.game import play
from chess_eval.gateway import Gateway, UnavailableError, prompt
from chess_eval.players import connect, engine_player

LOCAL = Model(name="Local", kind="local", model="example")
REMOTE = Model(name="Remote", kind="openrouter", model="provider/model")
RULES = Tournament(name="Test", players=[LOCAL, REMOTE], max_plies=2, requests_per_minute=6000)


def test_prompt_modes():
    board = chess.Board()
    board.push_uci("e2e4")
    assert "Black to move" in prompt(board, 1, False)
    assert "Legal moves" not in prompt(board, 1, False)
    assert "e7e5" in prompt(board, 2, True)
    assert "Attempt 2" in prompt(board, 2, True)
    assert board.fen() in prompt(board, 1, False)


def test_two_models_play_with_isolated_credentials(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    moves = iter(["e2e4", "e7e5"])

    def handler(request):
        body = json.loads(request.content)
        if body["model"] == LOCAL.model:
            assert request.url.host == "127.0.0.1"
            assert "authorization" not in request.headers
        else:
            assert request.url.host == "openrouter.ai"
            assert "authorization" in request.headers
            assert "Moves: e2e4" in body["messages"][1]["content"]
        assert body["max_tokens"] == RULES.max_tokens
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": next(moves)}}],
                "usage": {"total_tokens": 15},
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = Gateway(RULES, client)
            async with connect(LOCAL, gateway, "a") as a, connect(REMOTE, gateway, "b") as b:
                return await play(RULES, schedule(RULES)[0], {"Local": a, "Remote": b})

    game = asyncio.run(run())
    assert [a.uci for a in game.attempts] == ["e2e4", "e7e5"]
    assert [a.trace.tokens for a in game.attempts] == [15, 15]
    assert "placeholder" not in game.model_dump_json()


@pytest.mark.parametrize(
    "status,body",
    [
        (429, {}),
        (401, {}),
        (500, {}),
        (200, {"choices": [{"finish_reason": "error", "message": {"content": None}}]}),
        (200, {"choices": []}),
        (200, {"choices": [{"error": {"message": "internal"}, "message": {"content": None}}]}),
    ],
)
def test_provider_failure_never_awards_points(status, body):
    def handler(request):
        return httpx.Response(status, json={**body, "detail": "private diagnostic"})

    async def run():
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
            connect(LOCAL, Gateway(RULES, client), "a") as player,
        ):
            await play(RULES, schedule(RULES)[0], {"Local": player})

    with pytest.raises(UnavailableError) as error:
        asyncio.run(run())
    assert "private diagnostic" not in str(error.value)


def test_stockfish_settings_and_cleanup(monkeypatch):
    engine = AsyncMock()
    engine.play.return_value.move = chess.Move.from_uci("e2e4")
    transport = Mock()
    monkeypatch.setenv("STOCKFISH_PATH", str(Path(__file__)))
    monkeypatch.setattr(chess.engine, "popen_uci", AsyncMock(return_value=(transport, engine)))
    player = Stockfish(name="Engine", kind="stockfish", skill=7, nodes=1000)

    async def run():
        engine.returncode = asyncio.get_running_loop().create_future()
        engine.returncode.set_result(0)
        async with engine_player(player, 5) as choose:
            assert (await choose(chess.Board(), 1)).text == "e2e4"

    asyncio.run(run())
    engine.configure.assert_awaited_once_with({"Skill Level": 7})
    assert engine.play.await_args.args[1].nodes == 1000
    transport.close.assert_called_once()
