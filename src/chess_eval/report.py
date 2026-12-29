"""Export a self-contained replay viewer, PGN and machine-readable standings."""

import csv
import io
import json
from dataclasses import asdict
from pathlib import Path

import chess
import chess.pgn
import chess.svg

from .config import CLOCKS, Tournament, schedule
from .game import Clock, Game, replay
from .scores import standings
from .tournament import Manifest, save


def frames(rules: Tournament, game: Game, notation: chess.pgn.Game) -> list[dict[str, object]]:
    """Attach recorded times to PGN and derive the board and clocks at every ply."""
    current = chess.Board()
    f = game.fixture
    clock = Clock(rules, f)
    attempts = iter(game.attempts)

    def frame(uci: str, san: str, elapsed: int | None) -> dict[str, object]:
        king = current.king(current.turn)
        return dict(
            uci=uci,
            san=san,
            fen=current.fen(),
            ms=elapsed,
            white=clock.remaining[f.white],
            black=clock.remaining[f.black],
            check=chess.square_name(king) if king is not None and current.is_check() else None,
        )

    result = [frame("", "", None)]
    for ply, node in enumerate(notation.mainline()):
        elapsed = None
        if ply >= len(f.opening.moves):
            elapsed = 0
            for attempt in attempts:
                clock.charge(attempt)
                elapsed += attempt.elapsed_ms
                if attempt.uci:
                    break
            if clock.timed:
                player = f.white if current.turn else f.black
                node.set_clock(clock.remaining[player] / 1000)
            node.set_emt(elapsed / 1000)
        san = current.san_and_push(node.move)
        result.append(frame(node.move.uci(), san, elapsed))
    for attempt in attempts:
        clock.charge(attempt)
    result[-1].update(white=clock.remaining[f.white], black=clock.remaining[f.black])
    return result


def export(directory: Path, manifest: Manifest, games: list[Game]) -> None:
    rules = manifest.rules
    fixtures = schedule(rules)
    base, increment = CLOCKS[rules.mode]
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
        notation.headers["TimeControl"] = f"{base}+{increment}" if base else "-"
        moves = frames(rules, game, notation)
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
                moves=moves,
                last_attempt_ms=game.attempts[-1].elapsed_ms,
                truncated=game.attempts[-1].trace.truncated,
                late_move=game.attempts[-1].uci if game.reason.startswith("time") else None,
            )
        )
    data = json.dumps(
        {
            "rules": rules.model_dump(),
            "total": rules.game_count,
            "rows": rows,
            "games": records,
            "base": base,
            "increment": increment,
            "created": manifest.created.date().isoformat(),
        },
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    root = Path(__file__).parent
    template = (root / "report.html").read_text(encoding="utf-8")
    pieces = "".join(
        f'<template id="piece-{symbol}">'
        f"{chess.svg.piece(chess.Piece.from_symbol(symbol))}</template>"
        for symbol in "kqrbnpKQRBNP"
    )
    html = (
        template.replace("<!--pieces-->", pieces)
        .replace("/*style*/", (root / "viewer.css").read_text(encoding="utf-8"))
        .replace("/*script*/", (root / "viewer.js").read_text(encoding="utf-8"))
        .replace("/*data*/", data)
    )
    save(directory / "standings.csv", buffer.getvalue())
    save(directory / "games.pgn", "\n\n".join(pgn) + "\n")
    save(directory / "index.html", html)
