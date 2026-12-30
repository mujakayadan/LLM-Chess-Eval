"""Test the two close knockout tiebreaks at deeper fixed node budgets."""

import chess.engine
from audit import ANALYSIS, table
from protocol import ENGINE, OUTPUT, evaluate, resolve

from chess_eval.game import Game, replay
from chess_eval.tournament import Manifest, read_record


def main() -> None:
    rows = []
    with chess.engine.SimpleEngine.popen_uci(str(ENGINE)) as engine:
        engine.configure({"Threads": 1, "Hash": 16, "UCI_ShowWDL": True})
        for label in ("r3-m2", "r4-m1"):
            directory = OUTPUT / label
            rules = Manifest.model_validate_json(read_record(directory / "manifest.json")).rules
            games = [
                Game.model_validate_json(read_record(directory / f"game-{n:04}.json"))
                for n in (1, 2)
            ]
            finals = [replay(rules, g.fixture, g) for g in games]
            for nodes in (100_000, 400_000, 1_600_000, 6_400_000):
                results = [evaluate(engine, b, nodes) for b in finals]
                outcome = resolve(games, results)
                rows.append(
                    dict(
                        match=label,
                        nodes=nodes,
                        first=outcome["first"],
                        second=outcome["second"],
                        white_cp_1=results[0][1],
                        white_cp_2=results[1][1],
                        second_total=(2000 - results[0][0] + results[1][0]) / 2000,
                        winner=outcome["winner"],
                        criterion=outcome["criterion"],
                    )
                )
    table(ANALYSIS / "sensitivity.csv", rows)


if __name__ == "__main__":
    main()
