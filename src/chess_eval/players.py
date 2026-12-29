"""Player adapters. A transport failure stops the run before any points are awarded."""

import asyncio
import os
import random
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import chess
import chess.engine

from .config import Bot, Model, Player, Stockfish
from .gateway import Gateway, Reply, UnavailableError

Choose = Callable[[chess.Board, int], Awaitable[Reply]]


def baseline(bot: Bot, seed: str) -> Choose:
    async def choose(board: chess.Board, attempt: int) -> Reply:
        rng = random.Random(f"{seed}/{board.ply()}")  # noqa: S311 - reproducible bot play
        moves = sorted(board.legal_moves, key=chess.Move.uci)
        if bot.kind == "random":
            return Reply(rng.choice(moves).uci())

        def score(move: chess.Move) -> int:
            if board.gives_checkmate(move):
                return 100
            if bot.kind == "checks" and board.gives_check(move):
                return 20
            victim = (
                chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
            )
            values = (0, 1, 3, 3, 5, 9, 0)
            return values[victim or 0] + values[move.promotion or 0]

        rng.shuffle(moves)
        return Reply(max(moves, key=score).uci())

    return choose


def engine_path() -> Path:
    path = Path(os.getenv("STOCKFISH_PATH") or "")
    if not path.is_file():
        raise UnavailableError("Set STOCKFISH_PATH to a trusted Stockfish executable")
    return path.resolve()


@asynccontextmanager
async def engine_player(player: Stockfish, seconds: float) -> AsyncGenerator[Choose]:
    try:
        async with asyncio.timeout(seconds):
            environment = {
                k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "TMP") if k in os.environ
            }
            transport, engine = await chess.engine.popen_uci(str(engine_path()), env=environment)
        try:
            async with asyncio.timeout(seconds):
                await engine.configure({"Skill Level": player.skill})

            async def choose(board: chess.Board, attempt: int) -> Reply:
                async with asyncio.timeout(seconds):
                    result = await engine.play(board, chess.engine.Limit(nodes=player.nodes))
                if result.move is None or result.move not in board.legal_moves:
                    raise UnavailableError(f"{player.name} returned no legal move")
                return Reply(result.move.uci())

            yield choose
        finally:
            transport.close()
            async with asyncio.timeout(seconds):
                await engine.returncode
    except (TimeoutError, OSError, chess.engine.EngineError) as exc:
        raise UnavailableError(f"{player.name} engine failed ({type(exc).__name__})") from None


@asynccontextmanager
async def connect(player: Player, gateway: Gateway, seed: str) -> AsyncGenerator[Choose]:
    if isinstance(player, Stockfish):
        async with engine_player(player, gateway.rules.timeout_seconds) as choose:
            yield choose
    elif isinstance(player, Model):

        async def query(board: chess.Board, attempt: int) -> Reply:
            return await gateway.query(player, board, attempt)

        yield query
    else:
        yield baseline(player, seed)
