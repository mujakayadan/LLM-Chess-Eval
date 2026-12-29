"""Persist only completed fixtures. Validate saved games before making any new calls."""

import asyncio
import hashlib
import platform
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import chess
import httpx

from .config import Fixture, Model, Record, Stockfish, Tournament, schedule
from .game import Game, play, replay
from .gateway import Gateway, api_key
from .players import connect, engine_path


class Manifest(Record):
    created: datetime
    rules: Tournament
    python: str
    chess: str
    code_sha256: str
    engine_sha256: str | None


def fingerprint(rules: Tournament, created: datetime) -> Manifest:
    digest = hashlib.sha256()
    for source in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(source.name.encode())
        digest.update(source.read_text(encoding="utf-8").encode())
    engine_hash = None
    if any(isinstance(p, Stockfish) for p in rules.players):
        with engine_path().open("rb") as stream:
            engine_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    return Manifest(
        created=created,
        rules=rules,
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
        content = stream.read(2_000_001)
    if len(content) > 2_000_000:
        raise ValueError(f"Oversized tournament file: {path.name}")
    return content


def prepare(rules: Tournament, directory: Path, resume: bool) -> tuple[Manifest, list[Game]]:
    fixtures = schedule(rules)
    path = directory / "manifest.json"
    saved: list[Game] = []
    if resume:
        manifest = Manifest.model_validate_json(read_record(path))
        if manifest != fingerprint(rules, manifest.created):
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
    else:
        manifest = fingerprint(rules, datetime.now(UTC))
    for player in rules.players:
        if isinstance(player, Model):
            api_key(player)
    if not resume:
        directory.mkdir(parents=True, exist_ok=False)
        save(path, manifest.model_dump_json(indent=2))
    return manifest, saved


async def run_games(rules: Tournament, directory: Path, games: list[Game]) -> None:
    players = {p.name: p for p in rules.players}
    completed = {game.fixture.number for game in games}
    async with httpx.AsyncClient(trust_env=False, timeout=rules.timeout_seconds) as client:
        gateway = Gateway(rules, client)
        for fixture in schedule(rules):
            if fixture.number in completed:
                continue
            async with AsyncExitStack() as stack:
                choices = {}
                for name in (fixture.white, fixture.black):
                    seed = f"{rules.seed}/{fixture.repeat}/{fixture.opening.name}/{name}"
                    choices[name] = await stack.enter_async_context(
                        connect(players[name], gateway, seed)
                    )
                game = await play(rules, fixture, choices)
            await asyncio.to_thread(save, checkpoint(directory, fixture), game.model_dump_json())
            games.append(game)
            print(
                f"[{len(games)}/{rules.game_count}] {fixture.white} vs {fixture.black}"
                f"  {game.result}  {game.reason}",
                flush=True,
            )
