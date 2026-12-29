"""The same adjudicator drives live games and verifies saved games."""

from collections.abc import Awaitable, Callable, Sequence
from time import monotonic
from typing import Literal

import chess
from pydantic import Field

from .config import CLOCKS, Fixture, Name, Record, Tournament, legal_move
from .gateway import Trace
from .players import Choose


class Attempt(Record):
    player: Name
    uci: str | None
    elapsed_ms: int = Field(ge=0)
    trace: Trace


class Game(Record):
    fixture: Fixture
    attempts: list[Attempt] = Field(max_length=3000)
    result: Literal["1-0", "0-1", "1/2-1/2"]
    reason: str


class Clock:
    """Bill response latency, including invalid retries, but exclude queue pacing."""

    def __init__(self, rules: Tournament, fixture: Fixture):
        base, increment = CLOCKS[rules.mode]
        self.remaining = {fixture.white: base * 1000, fixture.black: base * 1000}
        self.timed = base > 0
        self.increment = increment * 1000

    def charge(self, attempt: Attempt) -> bool:
        if not self.timed:
            return False
        name = attempt.player
        self.remaining[name] = max(0, self.remaining[name] - attempt.elapsed_ms)
        if self.remaining[name] == 0:
            return True
        if attempt.uci:
            self.remaining[name] += self.increment
        return False


class Arbiter:
    def __init__(self, rules: Tournament, fixture: Fixture):
        self.clock = Clock(rules, fixture)
        self.rules = rules
        self.fixture = fixture
        self.board = fixture.opening.board()
        self.attempts: list[Attempt] = []
        self.failures = 0
        self.plies = 0

    @property
    def player(self) -> str:
        return self.fixture.white if self.board.turn else self.fixture.black

    def accept(self, attempt: Attempt) -> Game | None:
        if attempt.player != self.player:
            raise ValueError("Attempt is out of turn")
        self.attempts.append(attempt)
        if attempt.trace.truncated and attempt.uci is not None:
            raise ValueError("Truncated reply cannot supply a move")
        if self.clock.charge(attempt):
            no_mate = self.board.has_insufficient_material(not self.board.turn)
            return Game(
                fixture=self.fixture,
                attempts=self.attempts,
                reason="time_insufficient_material" if no_mate else "time",
                result="1/2-1/2" if no_mate else ("0-1" if self.board.turn else "1-0"),
            )
        if attempt.uci is None:
            self.failures += 1
            if self.failures == self.rules.attempts:
                return Game(
                    fixture=self.fixture,
                    attempts=self.attempts,
                    reason="forfeit",
                    result="0-1" if self.board.turn else "1-0",
                )
            return None
        move = legal_move(self.board, attempt.uci)
        if move is None:
            raise ValueError("Invalid recorded move")
        self.board.push(move)
        self.plies += 1
        self.failures = 0
        outcome = self.board.outcome()
        if outcome:
            return Game(
                fixture=self.fixture,
                attempts=self.attempts,
                result="1/2-1/2"
                if outcome.winner is None
                else ("1-0" if outcome.winner else "0-1"),
                reason=outcome.termination.name.lower(),
            )
        if self.plies == self.rules.max_plies:
            return Game(
                fixture=self.fixture, attempts=self.attempts, result="1/2-1/2", reason="ply_limit"
            )
        return None


def valid_move(board: chess.Board, reply: str) -> str | None:
    move = legal_move(board, reply.strip())
    return move.uci() if move else None


async def play(
    rules: Tournament,
    fixture: Fixture,
    players: dict[str, Choose],
    saved: Sequence[Attempt] = (),
    record: Callable[[Attempt], Awaitable[None]] | None = None,
) -> Game:
    arbiter = Arbiter(rules, fixture)
    for i, previous in enumerate(saved):
        finished = arbiter.accept(previous)
        if finished:
            if i + 1 != len(saved):
                raise ValueError("Unexpected attempts after end of game")
            return finished
    while True:
        name = arbiter.player
        start = monotonic()
        reply = await players[name](arbiter.board, arbiter.failures + 1)
        attempt = Attempt(
            player=name,
            uci=None if reply.trace.truncated else valid_move(arbiter.board, reply.text),
            elapsed_ms=reply.request_ms
            if reply.request_ms is not None
            else round((monotonic() - start) * 1000),
            trace=reply.trace,
        )
        if record:
            await record(attempt)
        game = arbiter.accept(attempt)
        if game:
            return game


def replay(rules: Tournament, fixture: Fixture, game: Game) -> chess.Board:
    arbiter = Arbiter(rules, fixture)
    for attempt in game.attempts:
        finished = arbiter.accept(attempt)
        if finished:
            if finished != game:
                raise ValueError(f"Game {fixture.number} disagrees with the schedule or result")
            return arbiter.board
    raise ValueError(f"Incomplete game {fixture.number}")
