"""Report phase-specific coverage and matched decision quality from verified records."""

import csv
from collections import defaultdict
from statistics import mean

from audit import ANALYSIS, table
from protocol import HERE, OUTPUT, field

from chess_eval.game import Game
from chess_eval.tournament import read_record


def rows(name: str) -> list[dict[str, str]]:
    with (ANALYSIS / name).open(encoding="utf-8") as data:
        return list(csv.DictReader(data))


def report(league: bool) -> None:
    records = defaultdict(list)
    moves = defaultdict(list)
    games = defaultdict(list)
    name = "league" if league else "cup"
    for row in rows("games.csv"):
        label = row["match"]
        if label.startswith("play-") or (label == "league") != league:
            continue
        num = int(row["game"])
        path = OUTPUT / label / f"game-{num:04}.json"
        game = Game.model_validate_json(read_record(path))
        for player in (game.fixture.white, game.fixture.black):
            games[player].append(game)
        for a in game.attempts:
            records[a.player].append(a)
        if int(row["plies"]):
            for move in rows(f"{label}-{num:02}.csv"):
                if int(move["options"]) > 1:
                    moves[move["player"]].append(move)
    if not games:
        return
    summary = []
    for model in field():
        if model.name not in games:
            continue
        name_rows = moves[model.name]
        attempts = records[model.name]
        summary.append(
            dict(
                model=model.name,
                games=len(games[model.name]),
                moves=sum(a.uci is not None for a in attempts),
                responses=len(attempts),
                truncated=sum(a.trace.truncated for a in attempts),
                reasoning_max=max((a.trace.reasoning_tokens or 0 for a in attempts), default=0),
                excess=sum((a.trace.reasoning_tokens or 0) > 8192 for a in attempts),
                eligible=len(name_rows),
                mean_loss=round(mean(float(r["loss"]) for r in name_rows), 3)
                if name_rows
                else None,
                drops=sum(float(r["loss"]) >= 20 for r in name_rows),
                cost=round(sum(a.trace.cost_usd or 0 for a in attempts), 9),
            )
        )
    table(ANALYSIS / f"{name}-models.csv", summary)
    if not league and len(games) == 16:
        table(HERE / "paper" / "figures" / "coverage.csv", summary)


def matched() -> None:
    cases = defaultdict(dict)
    for row in rows("modes.csv"):
        cases[row["player"], row["board"]][row["mode"]] = row
    complete = [c for c in cases.values() if all(r["uci"] for r in c.values())]
    summary = []
    for mode in ("open", "legal", "five"):
        replies = [c[mode] for c in cases.values()]
        matched_rows = [c[mode] for c in complete]
        summary.append(
            dict(
                mode=mode,
                replies=len(replies),
                valid=sum(bool(r["uci"]) for r in replies),
                truncated=sum(r["truncated"] == "True" for r in replies),
                matched=len(complete),
                top=sum(int(r["top"]) for r in matched_rows),
                loss=round(mean(float(r["loss"]) for r in matched_rows), 3) if complete else None,
                drops=sum(float(r["loss"]) >= 20 for r in matched_rows),
                cost=round(sum(float(r["cost"]) for r in replies), 9),
            )
        )
    table(ANALYSIS / "conditions.csv", summary)


if __name__ == "__main__":
    report(False)
    report(True)
    if (ANALYSIS / "modes.csv").exists():
        matched()
