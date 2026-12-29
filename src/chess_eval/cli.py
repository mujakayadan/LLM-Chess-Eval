"""Command-line interface for previewing and running a tournament."""

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv
from filelock import FileLock, Timeout

from .catalog import catalog, revisions
from .config import CLOCKS, Model, Tournament, schedule
from .gateway import UnavailableError
from .report import export
from .scores import standings
from .tournament import prepare, run_games


def preview(rules: Tournament, check_models: bool = False) -> None:
    if check_models:
        for identifier, revision in revisions(rules).items():
            print(f"{identifier}  ->  {revision}")
    models = sum(isinstance(p, Model) for p in rules.players)
    per_player = (rules.game_count // len(rules.players)) * rules.max_plies * rules.attempts
    calls = per_player * models
    print(f"{rules.name} | {rules.game_count} games | at most {calls} model requests")
    hosted_calls = per_player * len(rules.hosted)
    base, increment = CLOCKS[rules.mode]
    print(f"Clock: {rules.mode} ({base // 60}+{increment})" if base else "Clock: untimed")
    if rules.spend_limit_usd:
        print(f"Pause after ${rules.spend_limit_usd:.2f} in reported costs")
    if hosted_calls:
        print(
            f"OpenRouter: up to {hosted_calls:,} requests, "
            f"{hosted_calls * rules.max_tokens:,} output tokens including reasoning"
        )
    for f in schedule(rules):
        print(f"{f.number:4}  {f.white} vs {f.black}  /  {f.opening.name}  /  set {f.repeat}")


def run(rules: Tournament, directory: Path, resume: bool, max_requests: int | None = None) -> None:
    if max_requests is not None and max_requests < 1:
        raise ValueError("--max-requests must be positive")
    directory.parent.mkdir(parents=True, exist_ok=True)
    lock = directory.with_name(f".{directory.name}.lock")
    with FileLock(lock, timeout=0):
        manifest, games = prepare(rules, directory, resume)
        try:
            asyncio.run(run_games(rules, directory, games, max_requests))
        finally:
            if games:
                export(directory, manifest, games)
                for row in standings(rules, games):
                    print(f"{row.points:5.1f}  {row.name}  {row.wins}W {row.draws}D {row.losses}L")
                print((directory / "index.html").resolve())


def main() -> int:
    parser = argparse.ArgumentParser(description="Paired round-robin chess benchmark")
    commands = parser.add_subparsers(required=True, dest="action")
    models = commands.add_parser("models", help="List compatible OpenRouter IDs without a key")
    models.add_argument("filter", nargs="?", default="", help="Case-insensitive ID substring")
    plan = commands.add_parser("plan", help="Validate and list games without contacting players")
    plan.add_argument(
        "--check-models",
        action="store_true",
        help="Check hosted IDs against the public OpenRouter catalog",
    )
    start = commands.add_parser("run", help="Play a tournament and export reports")
    for command in (plan, start):
        command.add_argument("config", type=Path)
        command.add_argument("--pair", nargs=2, metavar=("A", "B"), help="Select two player names")
        command.add_argument("--mode", choices=tuple(CLOCKS), help="Override the tournament clock")
        command.add_argument("--opening", help="Select one named opening")
    start.add_argument("--out", type=Path, required=True, help="New tournament directory")
    start.add_argument(
        "--max-requests", type=int, help="Pause at this many hosted calls per invocation"
    )
    start.add_argument("--resume", action="store_true", help="Verify checkpoints and continue play")
    args = parser.parse_args()
    try:
        if args.action == "models":
            query = args.filter.casefold()
            entries = asyncio.run(catalog()).values()
            for model in sorted(entries, key=lambda m: (-m.created, m.id)):
                if query in model.id.casefold():
                    print(model.id, model.canonical_slug)
            return 0
        rules = Tournament.load(args.config).select(args.pair, args.opening, args.mode)
        if args.action == "plan":
            preview(rules, args.check_models)
        else:
            load_dotenv(Path(".env"), interpolate=False)
            run(rules, args.out.resolve(), args.resume, args.max_requests)
    except KeyboardInterrupt:
        print("Interrupted. Use --resume to continue from saved attempts.", file=sys.stderr)
        return 130
    except Timeout:
        print("Another tournament owns this output directory.", file=sys.stderr)
        return 1
    except FileExistsError:
        print("Output exists. Choose another --out or use --resume.", file=sys.stderr)
        return 1
    except (OSError, ValueError, UnavailableError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
