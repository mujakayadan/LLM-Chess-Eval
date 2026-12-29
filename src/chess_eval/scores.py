"""Calculate points and response quality from completed games."""

from dataclasses import dataclass

from .config import Tournament
from .game import Game


@dataclass
class Standing:
    name: str
    wins: int = 0
    draws: int = 0
    losses: int = 0
    forfeits: int = 0
    time_losses: int = 0
    invalid: int = 0
    turns: int = 0
    first_legal: int = 0
    attempts: int = 0
    elapsed_ms: int = 0
    tokens: int = 0
    reported: int = 0
    reasoning_tokens: int = 0
    reasoning_reported: int = 0
    cost_usd: float = 0
    cost_reported: int = 0
    truncated: int = 0

    @property
    def points(self) -> float:
        return self.wins + self.draws / 2

    @property
    def games(self) -> int:
        return self.wins + self.draws + self.losses

    @property
    def legal_percent(self) -> float | None:
        return round(100 * (1 - self.invalid / self.attempts), 2) if self.attempts else None

    @property
    def mean_ms(self) -> float | None:
        return round(self.elapsed_ms / self.attempts, 1) if self.attempts else None

    def sort_key(self) -> tuple[float, str]:
        return -self.points, self.name.casefold()


def standings(rules: Tournament, games: list[Game]) -> list[Standing]:
    rows = {player.name: Standing(player.name) for player in rules.players}
    for game in games:
        white, black = rows[game.fixture.white], rows[game.fixture.black]
        if game.result == "1/2-1/2":
            white.draws += 1
            black.draws += 1
        else:
            winner, loser = (white, black) if game.result == "1-0" else (black, white)
            winner.wins += 1
            loser.losses += 1
            loser.forfeits += game.reason == "forfeit"
            loser.time_losses += game.reason == "time"
        first = True
        for attempt in game.attempts:
            row = rows[attempt.player]
            row.turns += first
            row.first_legal += first and attempt.uci is not None
            first = attempt.uci is not None
            row.attempts += 1
            row.invalid += attempt.uci is None
            row.elapsed_ms += attempt.elapsed_ms
            trace = attempt.trace
            row.truncated += trace.truncated
            if trace.cost_usd is not None:
                row.cost_usd += trace.cost_usd
                row.cost_reported += 1
            if trace.reasoning_tokens is not None:
                row.reasoning_tokens += trace.reasoning_tokens
                row.reasoning_reported += 1
            if trace.tokens is not None:
                row.tokens += trace.tokens
                row.reported += 1
    return sorted(rows.values(), key=Standing.sort_key)
