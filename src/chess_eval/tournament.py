"""Checkpoint model attempts and verify completed games before continuing."""

import asyncio
import hashlib
import platform
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import chess
import httpx

from .catalog import revisions
from .config import Fixture, Model, Record, Stockfish, Tournament, schedule
from .game import Attempt, Game, play, replay
from .gateway import Gateway, api_key
from .players import connect, engine_path


class Manifest(Record):
    created: datetime
    rules: Tournament
    revisions: dict[str, str]
    python: str
    chess: str
    code_sha256: str
    engine_sha256: str | None


def fingerprint(rules: Tournament, created: datetime, resolved: dict[str, str]) -> Manifest:
    digest = hashlib.sha256()
    for module in ("game", "config", "gateway", "players", "tournament", "catalog"):
        source = Path(__file__).with_name(module + ".py")
        digest.update(source.name.encode())
        digest.update(source.read_text(encoding="utf-8").encode())
    engine_hash = None
    if any(isinstance(p, Stockfish) for p in rules.players):
        with engine_path().open("rb") as stream:
            engine_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    return Manifest(
        created=created,
        rules=rules,
        revisions=resolved,
        python=platform.python_version(),
        chess=chess.__version__,
        code_sha256=digest.hexdigest(),
        engine_sha256=engine_hash,
    )


def save(path: Path, content: str) -> None:
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(content)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def checkpoint(directory: Path, fixture: Fixture) -> Path:
    return directory / f"game-{fixture.number:04}.json"


def read_record(path: Path) -> bytes:
    with path.open("rb") as stream:
        content = stream.read(5_000_001)
    if len(content) > 5_000_000:
        raise ValueError(f"Oversized tournament file: {path.name}")
    return content


def prepare(rules: Tournament, directory: Path, resume: bool) -> tuple[Manifest, list[Game]]:
    fixtures = schedule(rules)
    path = directory / "manifest.json"
    saved: list[Game] = []
    if resume:
        manifest = Manifest.model_validate_json(read_record(path))
        if manifest != fingerprint(rules, manifest.created, manifest.revisions):
            raise ValueError(
                "Configuration, runtime or source changed. Use a new output directory."
            )
        for fixture in fixtures:
            record = checkpoint(directory, fixture)
            if record.exists():
                game = Game.model_validate_json(read_record(record))
                replay(rules, fixture, game)
                saved.append(game)
        if len(saved) == len(fixtures):
            return manifest, saved
    elif directory.exists():
        raise FileExistsError(directory)
    for player in rules.players:
        if isinstance(player, Model):
            api_key(player)
    resolved = revisions(rules)
    if resume:
        if resolved != manifest.revisions:
            raise ValueError("Model revisions changed. Use a new output directory.")
    else:
        manifest = fingerprint(rules, datetime.now(UTC), resolved)
        directory.mkdir(parents=True, exist_ok=False)
        save(path, manifest.model_dump_json(indent=2))
    return manifest, saved


class Journal:
    """Append one redacted record per response until the game file is committed."""

    def __init__(self, directory: Path, fixture: Fixture):
        self.path = directory / f"pending-{fixture.number:04}.jsonl"

    def load(self) -> list[Attempt]:
        if self.path.is_symlink():
            raise ValueError("Invalid journal path")
        if not self.path.exists():
            return []
        lines = read_record(self.path).splitlines()
        if len(lines) > 3000:
            raise ValueError("Too many saved attempts")
        return [Attempt.model_validate_json(line) for line in lines]

    def append(self, attempt: Attempt) -> None:
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(attempt.model_dump_json() + "\n")

    async def record(self, attempt: Attempt) -> None:
        await asyncio.to_thread(self.append, attempt)

    def finish(self, game: Game) -> None:
        save(checkpoint(self.path.parent, game.fixture), game.model_dump_json())
        self.path.unlink(missing_ok=True)


async def run_games(
    rules: Tournament, directory: Path, games: list[Game], max_requests: int | None = None
) -> None:
    players = {p.name: p for p in rules.players}
    completed = {game.fixture.number for game in games}
    async with httpx.AsyncClient(trust_env=False, timeout=rules.timeout_seconds) as client:
        gateway = Gateway(rules, client, max_requests)
        hosted = {p.name for p in rules.hosted}
        for completed_game in games:
            for attempt in completed_game.attempts:
                if attempt.player in hosted:
                    gateway.account(attempt.trace)
        for fixture in schedule(rules):
            if fixture.number in completed:
                continue
            names = (fixture.white, fixture.black)
            journal = Journal(directory, fixture)
            has_model = any(isinstance(players[n], Model) for n in names)
            previous = await asyncio.to_thread(journal.load) if has_model else []
            for attempt in previous:
                if attempt.player in hosted:
                    gateway.account(attempt.trace)
            async with AsyncExitStack() as stack:
                choices = {}
                for name in names:
                    seed = f"{rules.seed}/{fixture.repeat}/{fixture.opening.name}/{name}"
                    choices[name] = await stack.enter_async_context(
                        connect(players[name], gateway, seed)
                    )
                game = await play(
                    rules, fixture, choices, previous, journal.record if has_model else None
                )
            await asyncio.to_thread(journal.finish, game)
            games.append(game)
            print(
                f"[{len(games)}/{rules.game_count}] {fixture.white} vs {fixture.black}"
                f"  {game.result}  {game.reason}",
                flush=True,
            )
