"""Build a local bracket with links to the standard move-by-move replay viewer."""

import json
from html import escape

from protocol import HERE, OUTPUT, field

from chess_eval.game import Game
from chess_eval.tournament import read_record, save


def render() -> None:
    columns = []
    players = [p.name for p in field()]
    count = 0
    records = []
    for stage, title in enumerate(("Round of 16", "Quarterfinals", "Semifinals", "Final"), 1):
        winners = []
        links = []
        for i in range(0, len(players), 2):
            label = f"r{stage}-m{i // 2 + 1}"
            folder = OUTPUT / label
            target = folder / "decision.json"
            names = players[i : i + 2]
            result = json.loads(read_record(target)) if target.exists() else {}
            winner = result.get("winner", "")
            winners.append(winner)
            if winner:
                count += 1
                if winner not in names or names != [result["first"], result["second"]]:
                    raise ValueError(f"Inconsistent bracket at {label}")
                games = [
                    Game.model_validate_json(read_record(folder / f"game-{n:04}.json"))
                    for n in (1, 2)
                ]
                records.append((folder / "games.pgn").read_text(encoding="utf-8").strip())
                kinds = [g.reason.replace("_", " ") for g in games]
                reason = " / ".join(kinds) + " · " + result["criterion"]
                scores = [result["points"], 2 - result["points"]]
                tag = f'a href="{label}/index.html"'
            else:
                tag = "article"
                scores = ["", ""]
                reason = "Awaiting result" if all(names) else "Awaiting qualifiers"
            pair = "".join(
                f'<div class="{"winner" if name and name == winner else "player"}">'
                f"<span>{escape(name) if name else '—'}</span><b>{score}</b></div>"
                for name, score in zip(names, scores, strict=True)
            )
            links.append(f"<{tag}>{pair}<small>{escape(reason)}</small></{tag.split()[0]}>")
        columns.append(
            f'<section><h2>{title}</h2><div class="cards">{"".join(links)}</div></section>'
        )
        players = winners
    champion = players[0]
    status = f"Champion · {escape(champion)}" if champion else f"{count} / 15 matches complete"
    actions = []
    if records:
        save(OUTPUT / "cup.pgn", "\n\n".join(records) + "\n")
        actions.append('<a href="cup.pgn" download>Download games</a>')
    if (OUTPUT / "league" / "index.html").exists():
        actions.append('<a href="league/index.html">Points league →</a>')
    for mode, title in [("open", "No list"), ("legal", "All legal"), ("five", "Top five")]:
        if (OUTPUT / f"play-{mode}" / "index.html").exists():
            actions.append(f'<a href="play-{mode}/index.html">{title} →</a>')
    page = (HERE / "bracket.html").read_text(encoding="utf-8")
    save(
        OUTPUT / "index.html",
        page.replace("<!--bracket-->", "".join(columns))
        .replace("<!--status-->", status)
        .replace("<!--actions-->", "".join(actions)),
    )


if __name__ == "__main__":
    render()
