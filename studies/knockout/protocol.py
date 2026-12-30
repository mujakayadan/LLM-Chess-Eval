"""Frozen field, paired openings, and match resolution for the knockout study."""

import hashlib
from pathlib import Path
from typing import Literal

import chess
import chess.engine
from pydantic import Field, TypeAdapter

from chess_eval.config import Model, Opening, Tournament
from chess_eval.game import Game, replay

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
OUTPUT = PROJECT / "results" / "knockout"
ENGINE = PROJECT / "stockfish" / "stockfish.exe"
LIMIT = 20.0
TOKENS = 8192
PLIES = 40
NODES = 400_000
LINES = {
    "Sicilian Najdorf": "e4 c5 Nf3 d6 d4 cxd4 Nxd4 Nf6 Nc3 a6 Be3 e5 Nb3 Be6 f3 Be7",
    "Queens Gambit": "d4 d5 c4 e6 Nc3 Nf6 Bg5 Be7 e3 O-O Nf3 Nbd7 Rc1 c6 Bd3 dxc4 Bxc4 Nd5",
    "Ruy Lopez": "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7 Re1 b5 Bb3 d6 c3 O-O h3 Nb8",
    "Kings Indian": "d4 Nf6 c4 g6 Nc3 Bg7 e4 d6 Nf3 O-O Be2 e5 O-O Nc6 d5 Ne7",
    "French Winawer": "e4 e6 d4 d5 Nc3 Bb4 e5 c5 a3 Bxc3+ bxc3 Ne7 a4 Nbc6 Nf3 Qa5",
}


class Entrant(Model):
    kind: Literal["openrouter"]
    revision: str
    effort: Literal["low", "medium", "high"]
    prompt: float = Field(gt=0, allow_inf_nan=False)
    completion: float = Field(gt=0, allow_inf_nan=False)

    def player(self) -> Model:
        return Model.model_validate(self.model_dump(include=set(Model.model_fields)))


def field() -> list[Entrant]:
    entrants = TypeAdapter(list[Entrant]).validate_json((HERE / "field.json").read_bytes())
    if len(entrants) != 16 or len({p.model for p in entrants}) != 16:
        raise ValueError("Expected 16 distinct models")
    return entrants


def followup_field() -> list[Entrant]:
    # HY4.1 lists only high and off. Keep reasoning enabled for all entrants.
    return [
        p.model_copy(update={"effort": "high" if p.model == "tencent/hy4.1-flash" else "low"})
        for p in field()
    ]


def opening(index: int) -> Opening:
    name = list(LINES)[index]
    board = chess.Board()
    moves = [board.push_san(san).uci() for san in LINES[name].split()]
    return Opening(name=name, moves=moves)


def rules_for(names: list[Entrant], stage: int, label: str) -> Tournament:
    return Tournament(
        name=label,
        players=[p.player() for p in names],
        openings=[opening(stage)],
        show_legal_moves=True,
        max_plies=PLIES,
        attempts=3,
        max_tokens=TOKENS,
        spend_limit_usd=LIMIT,
        timeout_seconds=240,
        requests_per_minute=120,
    )


def evaluate(engine: chess.engine.SimpleEngine, board: chess.Board, nodes: int) -> tuple[int, int]:
    """Return expected half-thousandths and centipawns from White's side."""
    if board.is_game_over():
        score = {"1-0": 1, "0-1": -1, "1/2-1/2": 0}[board.result()]
        return 1000 + 1000 * score, 100_000 * score
    result = engine.analyse(board, chess.engine.Limit(nodes=nodes), game=object())
    wdl = result["wdl"].white()
    cp = result["score"].white().score(mate_score=100_000)
    if cp is None:
        raise ValueError("Missing terminal engine value")
    return 2 * wdl.wins + wdl.draws, cp


def resolve(games: list[Game], values: list[tuple[int, int]]) -> dict:
    first, second = games
    a, b = first.fixture.white, first.fixture.black
    if (second.fixture.white, second.fixture.black) != (b, a):
        raise ValueError("Match colors must be reversed")
    points = {"1-0": 2, "1/2-1/2": 1, "0-1": 0}
    diff = points[first.result] - points[second.result]
    criteria = [
        ("points", diff),
        ("expected score", values[0][0] - values[1][0]),
        ("centipawns", values[0][1] - values[1][1]),
        ("draw order", 1),
    ]
    reason, sign = next((key, value) for key, value in criteria if value)
    return dict(
        first=a,
        second=b,
        points=1 + diff / 2,
        winner=a if sign > 0 else b,
        criterion=reason,
        values=values,
    )


def judge(rules: Tournament, games: list[Game], nodes: int = NODES) -> dict:
    with chess.engine.SimpleEngine.popen_uci(str(ENGINE)) as engine:
        engine.configure({"Threads": 1, "Hash": 16, "UCI_ShowWDL": True})
        scores = [evaluate(engine, replay(rules, g.fixture, g), nodes) for g in games]
    return resolve(games, scores)


def engine_digest() -> str:
    with ENGINE.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
