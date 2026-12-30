"""Replay all completed boards and independently rescore moves with Stockfish."""

import csv
import hashlib
import io
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import chess
import chess.engine
import chess.pgn
from protocol import ENGINE, NODES, OUTPUT, engine_digest, evaluate, field, resolve, rules_for

from chess_eval.config import schedule
from chess_eval.game import Game, replay
from chess_eval.tournament import Manifest, read_record, save

ANALYSIS = OUTPUT / "analysis"
CHECK = 100_000


def table(path: Path, rows: list[dict]) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    save(path, buffer.getvalue())


def choice(engine: chess.engine.SimpleEngine, board: chess.Board, played: chess.Move) -> dict:
    def search(move: chess.Move | None = None):
        return engine.analyse(
            board,
            chess.engine.Limit(nodes=CHECK),
            game=object(),
            root_moves=[move] if move else None,
        )

    info = search()
    best = info["pv"][0]
    root = info["wdl"].pov(board.turn).expectation()
    reference = actual = root
    if played != best:
        reference = search(best)["wdl"].pov(board.turn).expectation()
        actual = search(played)["wdl"].pov(board.turn).expectation()
    return dict(
        reference=best.uci(),
        top=int(played == best),
        root=root,
        base=reference,
        played=actual,
        loss=round(100 * max(0, reference - actual), 4),
    )


def verify_candidates(games: list[Game]) -> None:
    candidates = json.loads(read_record(OUTPUT / "candidates.json"))
    for game in games:
        board = game.fixture.opening.board()
        for attempt in game.attempts:
            if not attempt.uci:
                continue
            allowed = candidates[board.fen()]
            legal = {m.uci() for m in board.legal_moves}
            if (
                attempt.uci not in allowed
                or not set(allowed) <= legal
                or len(set(allowed)) != min(5, len(legal))
            ):
                raise ValueError("Invalid Stockfish shortlist or reply")
            board.push_uci(attempt.uci)


def audit(path: Path) -> list[dict]:
    manifest = Manifest.model_validate_json(read_record(path / "manifest.json"))
    rules = manifest.rules
    fixtures = schedule(rules)
    saved = [read_record(path / f"game-{f.number:04}.json") for f in fixtures]
    games = [Game.model_validate_json(raw) for raw in saved]
    if path.name == "play-five":
        verify_candidates(games)
    rows: list[dict] = []
    pgn = io.StringIO((path / "games.pgn").read_text(encoding="utf-8"))
    with chess.engine.SimpleEngine.popen_uci(str(ENGINE)) as engine:
        engine.configure({"Threads": 1, "Hash": 16, "UCI_ShowWDL": True})
        for raw, g, f in zip(saved, games, fixtures, strict=True):
            final = replay(rules, f, g)
            note = chess.pgn.read_game(pgn)
            if (
                note is None
                or note.errors
                or list(note.mainline_moves()) != final.move_stack
                or note.headers["Result"] != g.result
                or note.headers["White"] != f.white
                or note.headers["Black"] != f.black
            ):
                raise ValueError(f"Incorrect PGN in {path.name}")
            fingerprint = hashlib.sha256(raw).hexdigest()
            end = {}
            for n in (CHECK, NODES):
                wdl, cp = evaluate(engine, final, n)
                end[f"wdl{n}"] = wdl
                end[f"cp{n}"] = cp
            moves = [a for a in g.attempts if a.uci]
            rows.append(
                dict(
                    match=path.name,
                    game=f.number,
                    white=f.white,
                    black=f.black,
                    result=g.result,
                    reason=g.reason,
                    plies=len(moves),
                    replies=len(g.attempts),
                    truncated=sum(a.trace.truncated for a in g.attempts),
                    cost=round(sum(a.trace.cost_usd or 0 for a in g.attempts), 10),
                    **end,
                )
            )
            out = ANALYSIS / f"{path.name}-{f.number:02}.csv"
            if out.exists():
                with out.open(encoding="utf-8") as src:
                    previous = list(csv.DictReader(src))
                if len(previous) == len(moves) and all(
                    r["record"] == fingerprint for r in previous
                ):
                    continue
            board = f.opening.board()
            positions = []
            for i, a in enumerate(moves, 1):
                move = chess.Move.from_uci(str(a.uci))
                positions.append(
                    dict(
                        match=path.name,
                        game=f.number,
                        turn=i,
                        player=a.player,
                        fen=board.fen(),
                        options=board.legal_moves.count(),
                        uci=a.uci,
                        san=board.san(move),
                        **choice(engine, board, move),
                        record=fingerprint,
                    )
                )
                board.push(move)
            if positions:
                table(out, positions)
    if path.name.startswith("r"):
        verified = resolve(games, [(r[f"wdl{NODES}"], r[f"cp{NODES}"]) for r in rows])
        if json.loads(json.dumps(verified)) != json.loads(read_record(path / "decision.json")):
            raise ValueError(f"Engine decision mismatch in {path.name}")
    return rows


def bracket() -> list[dict]:
    summary = []
    players = field()
    for stage in range(4):
        advances = []
        for i in range(0, len(players), 2):
            label = f"r{stage + 1}-m{i // 2 + 1}"
            pair = players[i : i + 2]
            path = OUTPUT / label
            expected = rules_for(pair, stage, label)
            manifest = Manifest.model_validate_json(read_record(path / "manifest.json"))
            if expected != manifest.rules:
                raise ValueError(f"Invalid match {label}")
            result = json.loads(read_record(path / "decision.json"))
            advances.append(next(p for p in pair if p.name == result["winner"]))
            summary.append({"match": label, **result})
        if stage == 2 and (OUTPUT / "league").is_dir():
            league = Manifest.model_validate_json(read_record(OUTPUT / "league" / "manifest.json"))
            if league.rules != rules_for(players, 4, "Semifinalist league"):
                raise ValueError("League field mismatch")
        players = advances
    return summary


def main() -> None:
    protocol = json.loads(read_record(OUTPUT / "protocol.json"))
    if protocol["engine"] != engine_digest():
        raise ValueError("Engine binary differs from the match arbiter")
    ANALYSIS.mkdir(exist_ok=True)
    paths = [p.parent for p in sorted(OUTPUT.glob("*/decision.json"))]
    if (OUTPUT / "league" / "game-0012.json").exists() and len(
        list(OUTPUT.glob("league/game-*.json"))
    ) == 12:
        paths.append(OUTPUT / "league")
    paths.extend(
        path for path in sorted(OUTPUT.glob("play-*")) if len(list(path.glob("game-*.json"))) == 2
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = [r for match in pool.map(audit, paths) for r in match]
    if rows:
        table(ANALYSIS / "games.csv", rows)
    if sum(p.name.startswith("r") for p in paths) == 15:
        by_match: dict[str, list[dict]] = {}
        for row in rows:
            by_match.setdefault(row["match"], []).append(row)
        results = bracket()
        for item in results:
            path = OUTPUT / item["match"]
            pair = by_match[item["match"]]
            games = [
                Game.model_validate_json(read_record(path / f"game-{i:04}.json")) for i in (1, 2)
            ]
            check = resolve(games, [(r[f"wdl{CHECK}"], r[f"cp{CHECK}"]) for r in pair])
            item["winner100k"] = check["winner"]
        table(ANALYSIS / "bracket.csv", results)
    print(
        len(rows),
        "verified games",
        dict(Counter(r["reason"] for r in rows)),
        sum(r["plies"] for r in rows),
        "moves",
    )


if __name__ == "__main__":
    main()
