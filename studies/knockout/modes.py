"""Matched single-decision experiment across three kinds of move assistance."""

import argparse
import asyncio
import json
import logging
import random
from collections import Counter
from contextvars import ContextVar

import chess
import chess.engine
from audit import ANALYSIS, choice, table
from filelock import FileLock
from protocol import ENGINE, HERE, OUTPUT, field, followup_field, rules_for
from provider import LegalClient, Session
from run import preflight

from chess_eval.game import Attempt, valid_move
from chess_eval.tournament import read_record, save

MODES = ("open", "legal", "five")
MODE = ContextVar("mode", default="legal")
TARGET = OUTPUT / "modes"


class ModeClient(LegalClient):
    concise = True

    def __init__(self, shortlists: dict[str, list[str]]):
        super().__init__(trust_env=False, timeout=600)
        self.shortlists = shortlists

    def candidates(self, fen: str, moves: list[str]) -> list[str] | None:
        if MODE.get() == "open":
            return None
        return self.shortlists[fen] if MODE.get() == "five" else moves


def positions() -> list[chess.Board]:
    boards = []
    for pos in json.loads((HERE / "positions.json").read_bytes()):
        board = chess.Board()
        for move in pos["moves"]:
            board.push_uci(move)
        if pos["fen"] != board.fen() or board.legal_moves.count() < 5:
            raise ValueError("Position history mismatch")
        boards.append(board)
    return boards


def shortlist(boards: list[chess.Board]) -> dict[str, list[str]]:
    with chess.engine.SimpleEngine.popen_uci(str(ENGINE)) as engine:
        engine.configure({"Threads": 1, "Hash": 16})
        return {
            b.fen(): sorted(
                line["pv"][0].uci()
                for line in engine.analyse(
                    b, chess.engine.Limit(nodes=400_000), multipv=5, game=object()
                )
            )
            for b in boards
        }


def tasks(count: int) -> list[tuple[int, int, str]]:
    cases = [(i, j, m) for i in range(len(field())) for j in range(count) for m in MODES]
    random.Random(20261229).shuffle(cases)  # noqa: S311 - reproducible experimental order
    lineup = field()
    return sorted(cases, key=lambda t: -lineup[t[0]].completion)


def record(i: int, j: int, mode: str):
    return TARGET / f"model-{i + 1:02}-board-{j + 1}-{mode}.json"


async def sample(boards: list[chess.Board], options: dict[str, list[str]]) -> None:
    lineup = followup_field()
    await preflight(lineup)
    async with ModeClient(options) as client:
        session = Session(client, rules_for(lineup, 0, "Decision experiment"), lineup)
        await session.begin()
        session.spent += 0.20  # Keep a margin for delayed usage reports.
        slots = asyncio.Semaphore(16)

        async def case(i: int, j: int, mode: str) -> None:
            path = record(i, j, mode)
            if path.exists():
                return
            async with slots:
                player = lineup[i].name
                b = boards[j].copy()
                MODE.set(mode)
                reply = await session.choose(player)(b, 1)
                move = None if reply.trace.truncated else valid_move(b, reply.text)
                if mode == "five" and move not in options[b.fen()]:
                    move = None
                a = Attempt(
                    player=player, uci=move, elapsed_ms=reply.request_ms or 0, trace=reply.trace
                )
                await asyncio.to_thread(save, path, a.model_dump_json())

        results = await asyncio.gather(
            *(case(*t) for t in tasks(len(boards))), return_exceptions=True
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result


def score(boards: list[chess.Board], options: dict[str, list[str]]) -> None:
    lineup = followup_field()
    rows = []
    scored = {}
    with chess.engine.SimpleEngine.popen_uci(str(ENGINE)) as engine:
        engine.configure({"Threads": 1, "Hash": 16, "UCI_ShowWDL": True})
        for i, j, mode in sorted(tasks(len(boards))):
            a = Attempt.model_validate_json(read_record(record(i, j, mode)))
            b = boards[j]
            row = dict(
                player=a.player,
                board=j + 1,
                mode=mode,
                uci=a.uci,
                truncated=a.trace.truncated,
                cost=a.trace.cost_usd,
                reasoning=a.trace.reasoning_tokens,
                top=None,
                loss=None,
            )
            if a.player != lineup[i].name:
                raise ValueError("Model mismatch")
            if a.uci:
                move = b.parse_uci(a.uci)
                if mode == "five" and a.uci not in options[b.fen()]:
                    raise ValueError("Move outside shortlist")
                if (j, a.uci) not in scored:
                    scored[j, a.uci] = choice(engine, b, move)
                result = scored[j, a.uci]
                row.update(top=result["top"], loss=result["loss"])
            rows.append(row)
    ANALYSIS.mkdir(exist_ok=True)
    table(ANALYSIS / "modes.csv", rows)
    print(Counter(r["mode"] for r in rows if r["uci"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["prepare", "run", "score"])
    task = parser.parse_args().task
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    data = positions()
    TARGET.mkdir(exist_ok=True, parents=True)
    path = TARGET / "shortlists.json"
    if task == "prepare":
        options = shortlist(data)
        if path.exists() and json.loads(read_record(path)) != options:
            raise ValueError("Shortlists changed")
        save(path, json.dumps(options, indent=2))
    else:
        options = json.loads(read_record(path))
        if task == "run":
            with FileLock(OUTPUT / ".lock", timeout=0):
                asyncio.run(sample(data, options))
        else:
            score(data, options)
