# /// script
# requires-python = "==3.13.*"
# dependencies = ["matplotlib==3.11.2"]
# ///
"""Regenerate the six panels with uv run --locked --script paper/figures/plot.py."""

import csv
from pathlib import Path

# The plot runs in its own locked uv script environment.
from matplotlib.figure import Figure  # ty: ignore[import-not-found]

DIRECTORY = Path(__file__).resolve().parent


def main() -> None:
    with (DIRECTORY / "games.csv").open(encoding="utf-8", newline="") as source:
        games = list(csv.DictReader(source))

    figure = Figure(figsize=(6.5, 3.85), layout="constrained")
    panels = figure.subplots(3, 2, sharex=True, sharey=True)
    for number, (panel, game) in enumerate(zip(panels.flat, games, strict=True), start=1):
        data = (DIRECTORY / f"game-{number}.dat").read_text(encoding="ascii")
        points = [tuple(map(float, row.split())) for row in data.splitlines()]
        ply, score = zip(*points, strict=True)
        if int(game["game"]) != number or ply != tuple(range(int(game["plies"]) + 1)):
            raise ValueError(f"Game {number} does not match the recorded moves")
        if not all(0 <= value <= 1 for value in score):
            raise ValueError(f"Invalid expected score in game {number}")

        players = [game[colour].split()[0] for colour in ("white", "black")]
        result = game["result"]
        title = f"{number}   {players[0]} vs {players[1]}     {result}   ({game['termination']})"
        panel.set_title(title, loc="left", size=8.5, weight="bold", color="#142F3D")
        panel.set(xticks=range(0, 161, 40), yticks=[0, 0.5, 1], xlim=(0, 160), ylim=(-0.05, 1.05))
        panel.spines[:].set_visible(False)
        panel.tick_params(length=0, labelsize=8, colors="#44606B")
        panel.set_facecolor("#F1F6F6")
        panel.grid(color="#D4E2E3", linewidth=0.6)
        panel.plot(ply, score, color="#006875", linewidth=1.2)
        panel.plot(ply[-1], score[-1], "o", color="#A9411B", markersize=4, clip_on=False)

    figure.supxlabel("Half-moves played", size=9)
    figure.supylabel("White's expected score", size=9)
    figure.savefig(DIRECTORY / "trajectories.pdf", metadata={"CreationDate": None})


if __name__ == "__main__":
    main()
