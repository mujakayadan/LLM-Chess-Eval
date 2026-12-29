"""Chat completions and optional discovery through the public OpenRouter catalog."""

import asyncio
import os
from dataclasses import dataclass
from time import monotonic

import chess
import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import MODEL_ID, Model, Tournament

OPENROUTER = "https://openrouter.ai/api/v1"
LOCAL = "http://127.0.0.1:11434/v1/chat/completions"
SYSTEM = "Play chess. Return exactly one legal move in lowercase UCI, e.g. e2e4 or a7a8q."


class Unavailable(Exception):
    """A player could not be queried. Safe to show without raw provider data."""


@dataclass(frozen=True)
class Reply:
    text: str
    tokens: int | None = None
    request_ms: int | None = None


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
    if model.kind == "local":
        return None
    value = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not value or not value.isascii() or any(c.isspace() or not c.isprintable() for c in value):
        raise Unavailable("Set OPENROUTER_API_KEY in the environment or .env for hosted models")
    return value


class Architecture(BaseModel):
    input_modalities: list[str]
    output_modalities: list[str]


class CatalogEntry(BaseModel):
    id: str
    architecture: Architecture
    supported_parameters: list[str]

    def compatible(self) -> bool:
        return (
            MODEL_ID.fullmatch(self.id) is not None
            and "text" in self.architecture.input_modalities
            and self.architecture.output_modalities == ["text"]
            and {"temperature", "max_tokens"}.issubset(self.supported_parameters)
        )


class Catalog(BaseModel):
    data: list[CatalogEntry] = Field(min_length=1)


async def fetch[Response: BaseModel](
    client: httpx.AsyncClient,
    request: httpx.Request,
    schema: type[Response],
    label: str,
    seconds: float,
    max_bytes: int,
) -> Response:
    try:
        async with asyncio.timeout(seconds):
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                response.raise_for_status()
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    raise Unavailable(f"{label} returned an unsupported encoding")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > max_bytes:
                        raise Unavailable(f"{label} response too large")
                    body.extend(chunk)
                return schema.model_validate_json(body, strict=True)
            finally:
                await response.aclose()
    except httpx.HTTPStatusError as exc:
        raise Unavailable(f"{label} returned HTTP {exc.response.status_code}") from None
    except (httpx.HTTPError, TimeoutError, ValidationError) as exc:
        raise Unavailable(f"{label} request failed ({type(exc).__name__})") from None


async def catalog() -> set[str]:
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        request = client.build_request(
            "GET", OPENROUTER + "/models", headers={"Accept-Encoding": "identity"}
        )
        result = await fetch(client, request, Catalog, "OpenRouter catalog", 15, 8_000_000)
    return {entry.id for entry in result.data if entry.compatible()}


class Gateway:
    def __init__(self, rules: Tournament, client: httpx.AsyncClient):
        self.rules = rules
        self.client = client
        self.next_request: dict[str, float] = {}

    async def query(self, model: Model, board: chess.Board, attempt: int) -> Reply:
        key = api_key(model)
        url = OPENROUTER + "/chat/completions" if model.kind == "openrouter" else LOCAL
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
        request = self.client.build_request("POST", url, json=payload, headers=headers)
        completion = await fetch(
            self.client, request, Completion, model.name, self.rules.timeout_seconds, 1_000_000
        )
        return Reply(
            completion.choices[0].message.content or "",
            completion.usage.total_tokens if completion.usage else None,
            round((monotonic() - started) * 1000),
        )
