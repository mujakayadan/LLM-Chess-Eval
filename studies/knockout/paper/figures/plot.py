# /// script
# requires-python = "==3.13.*"
# dependencies = ["matplotlib==3.11.2", "chess==2.1.0", "resvg-py==0.6.0"]
# ///
"""Draw the study figures from the analytical tables and a recorded position."""

import csv
from pathlib import Path

import chess
import chess.pgn
import chess.svg

# Plotting dependencies belong to the isolated uv script environment.
import resvg_py  # ty: ignore[import-not-found]
from matplotlib.figure import Figure  # ty: ignore[import-not-found]

ROOT = Path(__file__).resolve().parent
TEAL = "#006875"
ORANGE = "#A9411B"


def read(name: str) -> list[dict[str, str]]:
    with (ROOT / name).open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def position() -> None:
    row = read("queen.csv")[0]
    board = chess.Board(row["fen"])
    arrows = []
    for key, color in (("uci", ORANGE), ("reference", TEAL)):
        move = board.parse_uci(row[key])
        arrows.append(chess.pgn.Arrow(move.from_square, move.to_square, color=color + "dd"))
    svg = chess.svg.board(
        board,
        size=1200,
        arrows=arrows,
        colors={
            "square light": "#f6f1e5",
            "square dark": "#a4bdb8",
            "margin": "#163441",
            "coord": "#ffffff",
        },
    )
    (ROOT / "queen.png").write_bytes(resvg_py.svg_to_bytes(svg_string=svg))


def coverage() -> None:
    rows = sorted(read("coverage.csv"), key=lambda r: int(r["moves"]), reverse=True)
    figure = Figure(figsize=(6.45, 3.95), layout="constrained")
    axes = figure.subplots(1, 2, sharey=True)
    for ax, key, title, color in zip(
        axes,
        ("moves", "truncated"),
        ("Moves played", "Replies cut short"),
        (TEAL, ORANGE),
        strict=True,
    ):
        values = [int(r[key]) for r in rows]
        bars = ax.barh(range(len(rows)), values, height=0.55, color=color)
        ax.bar_label(bars, padding=3, size=8)
        ax.set_xlim(0, max(values) * 1.18 + 1)
        ax.set_title(title, size=10, color=color, loc="left", weight="bold")
        ax.set_yticks(range(len(rows)), [r["model"] for r in rows])
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, labelsize=8)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#DEEBE9", linewidth=0.6)
    axes[0].invert_yaxis()
    figure.savefig(ROOT / "coverage.pdf", metadata={"CreationDate": None})


if __name__ == "__main__":
    position()
    coverage()
