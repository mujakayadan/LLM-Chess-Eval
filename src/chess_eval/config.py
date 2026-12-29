"""Validated benchmark rules and color-balanced fixtures."""

import re
import tomllib
from itertools import combinations
from pathlib import Path
from typing import Annotated, Literal, Self

import chess
from pydantic import BaseModel, ConfigDict, Field, model_validator

UCI = re.compile("[a-h][1-8][a-h][1-8][qrbn]?")


def legal_move(board: chess.Board, text: str) -> chess.Move | None:
    if not UCI.fullmatch(text):
        return None
    try:
        move = chess.Move.from_uci(text)
    except ValueError:
        return None
    return move if move in board.legal_moves and move.uci() == board.uci(move) else None


Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 .'_+/-]{0,47}$")]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class Bot(Record):
    name: Name
    kind: Literal["random", "greedy", "checks"]


class Stockfish(Record):
    name: Name
    kind: Literal["stockfish"]
    skill: int = Field(ge=0, le=20)
    nodes: int = Field(default=10000, ge=1, le=100_000_000)


MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+:/-]{0,159}$")


class Model(Record):
    name: Name
    kind: Literal["openrouter", "local"]
    model: str = Field(pattern=MODEL_ID)
    revision: str | None = Field(default=None, pattern=MODEL_ID)

    @model_validator(mode="after")
    def validate_route(self) -> Self:
        if self.kind == "local" and self.revision is not None:
            raise ValueError("Only hosted entrants have OpenRouter revisions")
        return self


Player = Annotated[Bot | Model | Stockfish, Field(discriminator="kind")]


class Opening(Record):
    name: Name
    moves: list[Annotated[str, Field(max_length=5)]] = Field(default_factory=list, max_length=80)

    def board(self) -> chess.Board:
        board = chess.Board()
        for uci in self.moves:
            move = legal_move(board, uci)
            if move is None or board.is_game_over():
                raise ValueError("Opening must consist of legal moves")
            board.push(move)
        if board.is_game_over():
            raise ValueError("Opening ends the game")
        return board


CLOCKS = {"untimed": (0, 0), "bullet": (60, 0), "blitz": (180, 2), "rapid": (600, 5)}
Mode = Literal["untimed", "bullet", "blitz", "rapid"]


class Tournament(Record):
    mode: Mode = "untimed"
    spend_limit_usd: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    name: Name
    players: list[Player] = Field(min_length=2, max_length=32)
    openings: list[Opening] = Field(
        default=[Opening(name="Initial position")], min_length=1, max_length=100
    )
    seed: int = 42
    repeats: int = Field(default=1, ge=1, le=100)
    max_plies: int = Field(default=160, ge=1, le=600)
    attempts: int = Field(default=2, ge=1, le=5)
    show_legal_moves: bool = False
    timeout_seconds: float = Field(default=180.0, gt=0, le=600)
    requests_per_minute: int = Field(default=60, ge=1, le=6000)
    max_tokens: int = Field(default=8192, ge=8, le=131072)
    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None

    @model_validator(mode="after")
    def validate_field(self) -> Self:
        for group in (self.players, self.openings):
            names = [item.name.strip().casefold() for item in group]
            if len(names) != len(set(names)):
                raise ValueError("Player and opening names must each be unique")
        for opening in self.openings:
            opening.board()
        if self.game_count > 5000 or self.game_count * self.max_plies > 500_000:
            raise ValueError("Split this field into smaller tournaments")
        return self

    @property
    def hosted(self) -> list[Model]:
        return [p for p in self.players if isinstance(p, Model) and p.kind == "openrouter"]

    def select(self, pair: list[str] | None, opening: str | None, mode: str | None = None) -> Self:
        field = self.model_dump()
        if mode is not None:
            field["mode"] = mode
        if pair:
            selected = [p for p in self.players if p.name in pair]
            if len(selected) != 2:
                raise ValueError("Choose two different player names from the tournament")
            field["players"] = [p.model_dump() for p in selected]
        if opening:
            field["openings"] = [o.model_dump() for o in self.openings if o.name == opening]
            if not field["openings"]:
                raise ValueError("Unknown opening name")
        return type(self).model_validate(field)

    @property
    def game_count(self) -> int:
        size = len(self.players)
        return size * (size - 1) * len(self.openings) * self.repeats

    @classmethod
    def load(cls, path: Path) -> Self:
        with path.open("rb") as source:
            content = source.read(1_000_001)
        if len(content) > 1_000_000:
            raise ValueError("Configuration exceeds 1 MB")
        return cls.model_validate(tomllib.loads(content.decode("utf-8-sig")))


class Fixture(Record):
    number: int
    white: Name
    black: Name
    opening: Opening
    repeat: int


def schedule(rules: Tournament) -> list[Fixture]:
    games: list[Fixture] = []
    for repeat in range(1, rules.repeats + 1):
        for opening in rules.openings:
            for a, b in combinations(rules.players, 2):
                for white, black in ((a, b), (b, a)):
                    games.append(
                        Fixture(
                            number=len(games) + 1,
                            white=white.name,
                            black=black.name,
                            opening=opening,
                            repeat=repeat,
                        )
                    )
    return games
