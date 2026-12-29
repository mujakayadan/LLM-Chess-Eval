"""Bounded chat completions with explicit reasoning and sampling controls."""

import asyncio
import os
from dataclasses import dataclass, field
from time import monotonic

import chess
import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import MODEL_ID, Model, Record, Tournament

OPENROUTER = "https://openrouter.ai/api/v1"
LOCAL = "http://127.0.0.1:11434/v1/chat/completions"
SYSTEM = "Play chess. Return exactly one legal move in lowercase UCI, e.g. e2e4 or a7a8q."


class UnavailableError(Exception):
    """A player could not be queried. Safe to show without raw provider data."""


class Trace(Record):
    model: str | None = Field(default=None, pattern=MODEL_ID)
    provider: str | None = Field(default=None, max_length=120, pattern=r"^[^\x00-\x1f\x7f]+$")
    tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    truncated: bool = False


@dataclass(frozen=True)
class Reply:
    text: str
    trace: Trace = field(default_factory=Trace)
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
    finish_reason: str | None = None


class TokenDetails(BaseModel):
    reasoning_tokens: int | None = Field(default=None, ge=0)


class Usage(BaseModel):
    completion_tokens_details: TokenDetails | None = None
    cost: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    total_tokens: int = Field(ge=0)


class Completion(BaseModel):
    model: str | None = None
    provider: str | None = None
    error: None = None
    choices: list[Choice] = Field(min_length=1)
    usage: Usage | None = None


def api_key(model: Model) -> str | None:
    if model.kind == "local":
        return None
    value = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not value or not value.isascii() or any(c.isspace() or not c.isprintable() for c in value):
        raise UnavailableError(
            "Set OPENROUTER_API_KEY in the environment or .env for hosted models"
        )
    return value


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
                    raise UnavailableError(f"{label} returned an unsupported encoding")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > max_bytes:
                        raise UnavailableError(f"{label} response too large")
                    body.extend(chunk)
                return schema.model_validate_json(body, strict=True)
            finally:
                await response.aclose()
    except httpx.HTTPStatusError as exc:
        raise UnavailableError(f"{label} returned HTTP {exc.response.status_code}") from None
    except (httpx.HTTPError, TimeoutError, ValidationError) as exc:
        raise UnavailableError(f"{label} request failed ({type(exc).__name__})") from None


class Gateway:
    def __init__(
        self, rules: Tournament, client: httpx.AsyncClient, max_requests: int | None = None
    ):
        self.spend = 0.0
        self.remaining = max_requests
        self.rules = rules
        self.client = client
        self.next_request: dict[str, float] = {}

    def account(self, trace: Trace) -> None:
        if self.rules.spend_limit_usd is not None and trace.cost_usd is None:
            raise UnavailableError("Cannot enforce spending limit without hosted cost data")
        self.spend += trace.cost_usd or 0.0

    async def query(self, model: Model, board: chess.Board, attempt: int) -> Reply:
        key = api_key(model)
        url = OPENROUTER + "/chat/completions" if model.kind == "openrouter" else LOCAL
        headers = {"Accept-Encoding": "identity"}
        if key:
            if self.rules.spend_limit_usd is not None and self.spend >= self.rules.spend_limit_usd:
                raise UnavailableError("Reported cost reached the tournament spending limit")
            if self.remaining is not None:
                if self.remaining <= 0:
                    raise UnavailableError("Request limit reached. Continue with --resume.")
                self.remaining -= 1
            headers["Authorization"] = f"Bearer {key}"
        payload: dict[str, object] = {
            "model": model.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt(board, attempt, self.rules.show_legal_moves)},
            ],
            "max_tokens": self.rules.max_tokens,
        }
        if self.rules.temperature is not None:
            payload["temperature"] = self.rules.temperature
        if model.kind == "openrouter":
            payload["provider"] = {"require_parameters": True}
            if self.rules.reasoning_effort:
                payload["reasoning"] = {"effort": self.rules.reasoning_effort, "exclude": True}
        await asyncio.sleep(max(0, self.next_request.get(model.kind, 0) - monotonic()))
        started = monotonic()
        self.next_request[model.kind] = started + 60 / self.rules.requests_per_minute
        request = self.client.build_request("POST", url, json=payload, headers=headers)
        completion = await fetch(
            self.client, request, Completion, model.name, self.rules.timeout_seconds, 1_000_000
        )
        choice = completion.choices[0]
        if choice.finish_reason not in (None, "stop", "length"):
            raise UnavailableError(f"{model.name} did not return a normal completion")
        usage = completion.usage
        details = usage.completion_tokens_details if usage else None
        try:
            trace = Trace(
                model=completion.model,
                provider=completion.provider,
                tokens=usage.total_tokens if usage else None,
                reasoning_tokens=details.reasoning_tokens if details else None,
                cost_usd=usage.cost if usage and model.kind == "openrouter" else None,
                truncated=choice.finish_reason == "length",
            )
        except ValidationError:
            raise UnavailableError(f"{model.name} returned invalid response metadata") from None
        if key:
            self.account(trace)
        return Reply(choice.message.content or "", trace, round((monotonic() - started) * 1000))
