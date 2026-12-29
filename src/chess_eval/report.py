"""Export a self-contained replay viewer, PGN and machine-readable standings."""

import csv
import io
import json
from dataclasses import asdict
from pathlib import Path

import chess
import chess.pgn
import chess.svg

from .config import schedule
from .game import Game, replay
from .scores import standings
from .tournament import Manifest, save


def frames(board: chess.Board) -> list[tuple[str, str, str]]:
    current = chess.Board()
    result = [("", "", current.board_fen())]
    for move in board.move_stack:
        san = current.san_and_push(move)
        result.append((move.uci(), san, current.board_fen()))
    return result


def export(directory: Path, manifest: Manifest, games: list[Game]) -> None:
    rules = manifest.rules
    fixtures = schedule(rules)
    rows = [
        {
            **asdict(row),
            "points": row.points,
            "games": row.games,
            "legal_percent": row.legal_percent,
            "mean_ms": row.mean_ms,
        }
        for row in standings(rules, games)
    ]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    records = []
    pgn = []
    for game in sorted(games, key=lambda g: g.fixture.number):
        f = game.fixture
        board = replay(rules, fixtures[f.number - 1], game)
        notation = chess.pgn.Game.from_board(board)
        notation.headers.update(
            Event=rules.name,
            White=f.white,
            Black=f.black,
            Result=game.result,
            Round=str(f.number),
            Date=manifest.created.strftime("%Y.%m.%d"),
            Opening=f.opening.name,
            Termination=game.reason,
        )
        pgn.append(str(notation))
        records.append(
            dict(
                number=f.number,
                white=f.white,
                black=f.black,
                result=game.result,
                reason=game.reason,
                opening=f.opening.name,
                start=len(f.opening.moves),
                moves=frames(board),
            )
        )
    data = json.dumps(
        {"rules": rules.model_dump(), "total": rules.game_count, "rows": rows, "games": records},
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    root = Path(__file__).parent
    template = (root / "report.html").read_text(encoding="utf-8")
    pieces = "".join(
        f'<template id="piece-{symbol}">'
        f"{chess.svg.piece(chess.Piece.from_symbol(symbol))}</template>"
        for symbol in "kqrbnpKQRBNP"
    )
    html = template.replace("<!--pieces-->", pieces).replace("/*data*/", data)
    save(directory / "standings.csv", buffer.getvalue())
    save(directory / "games.pgn", "\n\n".join(pgn) + "\n")
    save(directory / "index.html", html)
