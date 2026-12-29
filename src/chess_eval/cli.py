"""Command-line interface for previewing and running a tournament."""

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv
from filelock import FileLock, Timeout

from .config import Model, Tournament, schedule
from .players import Unavailable
from .report import export
from .scores import standings
from .tournament import prepare, run_games


def preview(rules: Tournament) -> None:
    models = sum(isinstance(p, Model) for p in rules.players)
    calls = rules.game_count * rules.max_plies * rules.attempts * models // len(rules.players)
    print(f"{rules.name} | {rules.game_count} games | at most {calls} model requests")
    for f in schedule(rules):
        print(f"{f.number:4}  {f.white} vs {f.black}  /  {f.opening.name}  /  set {f.repeat}")


def run(rules: Tournament, directory: Path, resume: bool) -> None:
    directory.parent.mkdir(parents=True, exist_ok=True)
    lock = directory.with_name(f".{directory.name}.lock")
    with FileLock(lock, timeout=0):
        manifest, games = prepare(rules, directory, resume)
        try:
            asyncio.run(run_games(rules, directory, games))
        finally:
            if games:
                export(directory, manifest, games)
                for row in standings(rules, games):
                    print(f"{row.points:5.1f}  {row.name}  {row.wins}W {row.draws}D {row.losses}L")
                print((directory / "index.html").resolve())


def main() -> int:
    parser = argparse.ArgumentParser(description="Paired round-robin chess benchmark")
    commands = parser.add_subparsers(required=True, dest="action")
    plan = commands.add_parser("plan", help="Validate and list games without contacting players")
    plan.add_argument("config", type=Path)
    start = commands.add_parser("run", help="Play a tournament and export reports")
    start.add_argument("config", type=Path)
    start.add_argument("--out", type=Path, required=True, help="New tournament directory")
    start.add_argument("--resume", action="store_true", help="Verify and skip completed games")
    args = parser.parse_args()
    try:
        rules = Tournament.load(args.config)
        if args.action == "plan":
            preview(rules)
        else:
            load_dotenv(Path(".env"), interpolate=False)
            run(rules, args.out.resolve(), args.resume)
    except KeyboardInterrupt:
        print("Interrupted. Use --resume to continue from completed games.", file=sys.stderr)
        return 130
    except Timeout:
        print("Another tournament owns this output directory.", file=sys.stderr)
        return 1
    except FileExistsError:
        print("Output exists. Choose another --out or use --resume.", file=sys.stderr)
        return 1
    except (OSError, ValueError, Unavailable) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
