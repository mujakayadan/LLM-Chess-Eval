"""Player adapters. A transport failure stops the run before any points are awarded."""

import asyncio
import os
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

import chess
import chess.engine
import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import Bot, Model, Player, Stockfish, Tournament

SYSTEM = "Play chess. Return exactly one legal move in lowercase UCI, e.g. e2e4 or a7a8q."
ENDPOINTS = {
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "local": ("http://127.0.0.1:11434/v1/chat/completions", None),
}


class Unavailable(Exception):
    """A player could not be queried. Safe to show without raw provider data."""


@dataclass(frozen=True)
class Reply:
    text: str
    tokens: int | None = None
    request_ms: int | None = None


Choose = Callable[[chess.Board, int], Awaitable[Reply]]


def prompt(board: chess.Board, attempt: int, assisted: bool) -> str:
    side = "White" if board.turn else "Black"
    history = " ".join(move.uci() for move in board.move_stack)
    message = f"{side} to move\nFEN: {board.fen()}\nMoves: {history or '-'}"
    if assisted:
        message += "\nLegal moves: " + " ".join(sorted(m.uci() for m in board.legal_moves))
    if attempt > 1:
        message += f"\nAttempt {attempt}. The previous response was invalid. Try again."
    return message


class Message(BaseModel):
    content: str | None


class Choice(BaseModel):
    error: None = None
    message: Message


class Usage(BaseModel):
    total_tokens: int = Field(ge=0)


class Completion(BaseModel):
    error: None = None
    choices: list[Choice] = Field(min_length=1)
    usage: Usage | None = None


def api_key(model: Model) -> str | None:
    _, variable = ENDPOINTS[model.kind]
    if variable is None:
        return None
    value = os.getenv(variable, "").strip()
    if not value or not value.isascii() or any(c.isspace() or not c.isprintable() for c in value):
        raise Unavailable(f"Set {variable} for {model.name}")
    return value


class Gateway:
    def __init__(self, rules: Tournament, client: httpx.AsyncClient):
        self.rules = rules
        self.client = client
        self.next_request: dict[str, float] = {}

    async def query(self, model: Model, board: chess.Board, attempt: int) -> Reply:
        key = api_key(model)
        url, _ = ENDPOINTS[model.kind]
        headers = {"Accept-Encoding": "identity"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        payload = {
            "model": model.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt(board, attempt, self.rules.show_legal_moves)},
            ],
            "temperature": self.rules.temperature,
            "max_tokens": self.rules.max_tokens,
        }
        await asyncio.sleep(max(0, self.next_request.get(model.kind, 0) - monotonic()))
        started = monotonic()
        self.next_request[model.kind] = started + 60 / self.rules.requests_per_minute
        try:
            async with (
                asyncio.timeout(self.rules.timeout_seconds),
                self.client.stream("POST", url, json=payload, headers=headers) as response,
            ):
                response.raise_for_status()
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    raise Unavailable(f"{model.name} returned an unsupported encoding")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > 1_000_000:
                        raise Unavailable(f"{model.name} response too large")
                    body.extend(chunk)
                completion = Completion.model_validate_json(body, strict=True)
        except httpx.HTTPStatusError as exc:
            raise Unavailable(f"{model.name} returned HTTP {exc.response.status_code}") from None
        except (httpx.HTTPError, TimeoutError, ValidationError) as exc:
            raise Unavailable(f"{model.name} request failed ({type(exc).__name__})") from None
        return Reply(
            completion.choices[0].message.content or "",
            completion.usage.total_tokens if completion.usage else None,
            round((monotonic() - started) * 1000),
        )


def baseline(bot: Bot, rng: random.Random) -> Choose:
    async def choose(board: chess.Board, attempt: int) -> Reply:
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
        raise Unavailable("Set STOCKFISH_PATH to a trusted Stockfish executable")
    return path.resolve()


@asynccontextmanager
async def engine_player(player: Stockfish, seconds: float) -> AsyncIterator[Choose]:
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
                    raise Unavailable(f"{player.name} returned no legal move")
                return Reply(result.move.uci())

            yield choose
        finally:
            transport.close()
            async with asyncio.timeout(seconds):
                await engine.returncode
    except (TimeoutError, OSError, chess.engine.EngineError) as exc:
        raise Unavailable(f"{player.name} engine failed ({type(exc).__name__})") from None


@asynccontextmanager
async def connect(player: Player, gateway: Gateway, seed: str) -> AsyncIterator[Choose]:
    if isinstance(player, Stockfish):
        async with engine_player(player, gateway.rules.timeout_seconds) as choose:
            yield choose
    elif isinstance(player, Model):

        async def query(board: chess.Board, attempt: int) -> Reply:
            return await gateway.query(player, board, attempt)

        yield query
    else:
        yield baseline(player, random.Random(seed))
