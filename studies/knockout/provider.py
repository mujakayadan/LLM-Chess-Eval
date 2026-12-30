"""Bounded, resumable OpenRouter access without storing response text."""

import asyncio
import json
import logging
from dataclasses import replace
from time import monotonic

import chess
import httpx
from protocol import LIMIT, OUTPUT, TOKENS, Entrant

from chess_eval.config import Tournament
from chess_eval.gateway import OPENROUTER, Gateway, Reply, UnavailableError, api_key
from chess_eval.tournament import save

LOG = logging.getLogger("knockout")
SYSTEM = (
    "Play chess to win. Analyze the position, your opponent's threats and candidate moves. "
    "Choose the strongest legal move. Return only JSON with the chosen move "
    "in the move field, in lowercase UCI."
)


class LegalClient(httpx.AsyncClient):
    concise = False

    def candidates(self, fen: str, moves: list[str]) -> list[str] | None:
        return moves

    def build_request(self, method, url, **kwargs):
        data = kwargs.get("json")
        if method == "POST" and data:
            messages = data["messages"]
            prefix, options = messages[1]["content"].split("Legal moves: ", 1)
            fen = prefix.splitlines()[1].removeprefix("FEN: ")
            values = options.splitlines()
            moves = self.candidates(fen, values[0].split())
            schema: dict[str, object] = {"type": "string"}
            if moves is not None:
                schema["enum"] = moves
                values[0] = "Legal moves: " + " ".join(moves)
                messages[1]["content"] = prefix + "\n".join(values)
            else:
                messages[1]["content"] = prefix.rstrip()
            messages[0]["content"] = SYSTEM
            if self.concise:
                messages[0]["content"] += (
                    " Aim to finish analysis within 1,500 tokens and leave space for the answer."
                )
            data["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "chess_move",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"move": schema},
                        "required": ["move"],
                        "additionalProperties": False,
                    },
                },
            }
        return super().build_request(method, url, **kwargs)


def decode(text: str) -> str:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return ""
    if isinstance(value, dict) and set(value) == {"move"} and isinstance(value["move"], str):
        return value["move"]
    return ""


async def balance(client: httpx.AsyncClient, model: Entrant) -> tuple[float, float]:
    headers = {"Authorization": f"Bearer {api_key(model)}"}
    key, account = await asyncio.gather(
        *(client.get(f"{OPENROUTER}/{path}", headers=headers) for path in ("key", "credits"))
    )
    k = key.raise_for_status().json()["data"]
    a = account.raise_for_status().json()["data"]
    credit = a["total_credits"] - a["total_usage"]
    if k["limit_remaining"] is not None:
        credit = min(credit, k["limit_remaining"])
    return k["usage"], credit


class Session:
    def __init__(self, client: LegalClient, rules: Tournament, field: list[Entrant]):
        self.client = client
        self.field = {p.name: p for p in field}
        self.gateways = {
            p.name: Gateway(
                rules.model_copy(update={"reasoning_effort": p.effort, "timeout_seconds": 600.0}),
                client,
            )
            for p in field
        }
        self.spent = 0.0
        self.reserved = 0.0
        self.next = 0.0
        self.available = asyncio.Condition()
        self.stopped = False

    async def begin(self) -> None:
        used, credit = await balance(self.client, next(iter(self.field.values())))
        path = OUTPUT / "budget.json"
        if not path.exists():
            if credit < LIMIT or list(OUTPUT.glob("*/manifest.json")):
                raise ValueError("Insufficient credit or missing study ledger")
            save(path, json.dumps({"start": used, "limit": LIMIT}))
        ledger = json.loads(path.read_text())
        start = ledger["start"]
        if ledger["limit"] != LIMIT or used < start:
            raise ValueError("Key usage or study limit changed")
        self.spent = max(used - start, LIMIT - credit, 0.0)
        if self.client.concise:
            spec = {p.model: p.effort for p in self.field.values()}
            target = OUTPUT / "followup.json"
            if target.exists() and json.loads(target.read_bytes()) != spec:
                raise ValueError("Follow-up settings changed")
            save(target, json.dumps(spec, indent=2))
        LOG.info("New session with %.4f USD available", LIMIT - self.spent)

    async def reserve(self, amount: float) -> None:
        async with self.available:
            await self.available.wait_for(
                lambda: (
                    self.stopped
                    or self.reserved < 1e-8
                    or self.spent + self.reserved + amount <= LIMIT
                )
            )
            if self.stopped or self.spent + self.reserved + amount > LIMIT:
                raise UnavailableError("Study paused before spending threshold")
            self.reserved += amount
            start = max(self.next, monotonic())
            self.next = start + 0.5
        try:
            await asyncio.sleep(max(0, start - monotonic()))
        except asyncio.CancelledError:
            await self.release(amount, 0.0)
            raise
        if self.stopped:
            await self.release(amount, 0.0)
            raise UnavailableError("Study is paused")

    async def release(self, amount: float, cost: float) -> None:
        async with self.available:
            self.reserved -= amount
            self.spent += cost
            self.available.notify_all()

    def choose(self, name: str):
        entrant = self.field[name]
        # Reserve full completion plus a conservative input allowance for each in-flight turn.
        # Endpoints can charge above the catalog minimum. Cover the highest observed
        # route including the large spreads on inexpensive flash models.
        reserve = max(0.04, (TOKENS * entrant.completion + 4096 * entrant.prompt) * 2.5)
        if entrant.model == "x-ai/grok-4.7":
            reserve = max(reserve, 0.45)

        async def request(board: chess.Board, attempt: int) -> Reply:
            for retry in range(4):
                await self.reserve(reserve)
                try:
                    reply = await self.gateways[name].query(entrant, board, attempt)
                except UnavailableError as exc:
                    # Keep the reservation for ambiguous transport failures until reconciliation.
                    await self.release(reserve, 0.0 if "HTTP " in str(exc) else reserve)
                    if retry == 3 or any(
                        x in str(exc) for x in ("HTTP 400", "HTTP 401", "HTTP 402", "cost")
                    ):
                        if "cost" in str(exc) or "HTTP 402" in str(exc):
                            self.stopped = True
                        raise
                    LOG.warning("%s, retrying", exc)
                    await asyncio.sleep(3 * 2**retry)
                    continue
                except BaseException:
                    await self.release(reserve, reserve)
                    raise
                cost = reply.trace.cost_usd
                await self.release(reserve, reserve if cost is None else cost)
                if cost is None:
                    self.stopped = True
                    raise UnavailableError("Missing response cost")
                if cost > reserve:
                    self.stopped = True
                    LOG.error("Charge %.6f above %.6f USD reservation for %s", cost, reserve, name)
                return replace(reply, text=decode(reply.text))
            raise RuntimeError("Retries exhausted")

        return request
