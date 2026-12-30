"""Play the same opening twice per interface with colors reversed."""

import asyncio
import json
import logging
from dataclasses import replace

import chess
from filelock import FileLock
from modes import MODE, MODES, ModeClient, shortlist
from protocol import OUTPUT, engine_digest, followup_field, rules_for
from provider import Session
from run import boards, preflight

from chess_eval.gateway import Reply
from chess_eval.tournament import read_record, save


class MatchSession(Session):
    client: ModeClient

    def choose(self, name: str):
        query = super().choose(name)

        async def play_move(board: chess.Board, attempt: int) -> Reply:
            if MODE.get() != "five":
                return await query(board, attempt)
            fen = board.fen()
            if fen not in self.client.shortlists:
                self.client.shortlists.update(await asyncio.to_thread(shortlist, [board.copy()]))
            reply = await query(board, attempt)
            if reply.text.strip() not in self.client.shortlists[fen]:
                return replace(reply, text="")
            return reply

        return play_move


async def experiment() -> None:
    lineup = followup_field()
    pair = lineup[:2]
    await preflight(pair)
    if json.loads(read_record(OUTPUT / "protocol.json"))["engine"] != engine_digest():
        raise ValueError("Stockfish binary changed")
    rules = rules_for(pair, 0, "Paired mode experiment")
    path = OUTPUT / "candidates.json"
    candidates = json.loads(read_record(path)) if path.exists() else {}
    async with ModeClient(candidates) as client:
        session = MatchSession(client, rules, lineup)
        await session.begin()
        session.spent += 0.20

        async def pair_of_games(mode: str) -> None:
            MODE.set(mode)
            label = f"play-{mode}"
            config = rules.model_copy(
                update={
                    "name": label,
                    "max_plies": 80,
                    "reasoning_effort": "low",
                    "show_legal_moves": mode != "open",
                }
            )
            await boards(session, config, label)

        results = await asyncio.gather(*(pair_of_games(m) for m in MODES), return_exceptions=True)
        save(path, json.dumps(client.shortlists, indent=2))
        for result in results:
            if isinstance(result, BaseException):
                raise result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with FileLock(OUTPUT / ".lock", timeout=0):
        asyncio.run(experiment())
