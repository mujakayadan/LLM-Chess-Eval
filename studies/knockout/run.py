"""Run the knockout, preserving attempts and exporting each color pair for replay."""

import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from filelock import FileLock
from protocol import HERE, OUTPUT, Entrant, engine_digest, field, followup_field, judge, rules_for
from provider import LegalClient, Session

from chess_eval.catalog import catalog
from chess_eval.config import Fixture, Tournament, schedule
from chess_eval.game import Game, play, replay
from chess_eval.report import export
from chess_eval.tournament import Journal, Manifest, checkpoint, fingerprint, read_record, save

LOG = logging.getLogger("knockout")


async def preflight(players: list[Entrant]) -> None:
    models = await catalog()
    for p in players:
        entry = models[p.model]
        if (
            entry.canonical_slug != p.revision
            or "structured_outputs" not in entry.supported_parameters
        ):
            raise ValueError(f"Review model route for {p.name}")
        entry.validate_settings(
            rules_for(players, 0, "Preflight").model_copy(update={"reasoning_effort": p.effort})
        )


def manifest_for(path: Path, rules: Tournament) -> Manifest:
    versions = {p.model: p.revision for p in rules.hosted if p.revision}
    target = path / "manifest.json"
    if target.exists():
        saved = Manifest.model_validate_json(read_record(target))
        if saved != fingerprint(rules, saved.created, versions):
            raise ValueError("Changed match configuration")
        return saved
    path.mkdir(parents=True, exist_ok=True)
    manifest = fingerprint(rules, datetime.now(UTC), versions)
    save(target, manifest.model_dump_json(indent=2))
    return manifest


async def game_at(session: Session, path: Path, rules: Tournament, f: Fixture) -> Game:
    record = checkpoint(path, f)
    if record.exists():
        game = Game.model_validate_json(read_record(record))
        replay(rules, f, game)
        return game
    j = Journal(path, f)
    players = {n: session.choose(n) for n in (f.white, f.black)}
    game = await play(rules, f, players, await asyncio.to_thread(j.load), j.record)
    await asyncio.to_thread(j.finish, game)
    LOG.info(
        "%s %s %s %s %s | %.4f USD",
        path.name,
        f.white,
        f.black,
        game.result,
        game.reason,
        session.spent,
    )
    return game


async def boards(session: Session, rules: Tournament, label: str) -> list[Game]:
    path = OUTPUT / label
    manifest = await asyncio.to_thread(manifest_for, path, rules)
    results = await asyncio.gather(
        *(game_at(session, path, rules, f) for f in schedule(rules)), return_exceptions=True
    )
    games = [r for r in results if isinstance(r, Game)]
    if games:
        await asyncio.to_thread(export, path, manifest, games)
    errors = [r for r in results if isinstance(r, BaseException)]
    for error in errors:
        LOG.error("%s paused: %s", label, error)
    if errors:
        raise errors[0]
    return games


async def match(session: Session, players: list[Entrant], stage: int, number: int) -> Entrant:
    label = f"r{stage + 1}-m{number}"
    rules = rules_for(players, stage, label)
    games = await boards(session, rules, label)
    result = await asyncio.to_thread(judge, rules, games)
    await asyncio.to_thread(save, OUTPUT / label / "decision.json", json.dumps(result, indent=2))
    LOG.info("%s advances on %s", result["winner"], result["criterion"])
    return next(p for p in players if p.name == result["winner"])


async def qualify(session: Session, lineup: list[Entrant], stage: int, number: int) -> Entrant:
    if stage == 0:
        players = lineup[2 * number - 2 : 2 * number]
    else:
        branches = await asyncio.gather(
            *(qualify(session, lineup, stage - 1, child) for child in (2 * number - 1, 2 * number)),
            return_exceptions=True,
        )
        for value in branches:
            if isinstance(value, BaseException):
                raise value
        players = [player for player in branches if isinstance(player, Entrant)]
    return await match(session, players, stage, number)


async def run(event: str) -> None:
    lineup = followup_field() if event == "league" else field()
    await preflight(lineup)
    setup = {
        "field": json.loads((HERE / "field.json").read_bytes()),
        "engine": engine_digest(),
        "rules": [rules_for(lineup, i, f"Stage {i + 1}").model_dump() for i in range(5)],
    }
    path = OUTPUT / "protocol.json"
    if path.exists() and json.loads(path.read_bytes()) != setup:
        raise ValueError("Changed study protocol")
    save(path, json.dumps(setup, indent=2))
    if event == "check":
        return
    async with LegalClient(trust_env=False, timeout=600) as client:
        client.concise = event == "league"
        session = Session(client, rules_for(lineup, 0, "Knockout"), lineup)
        await session.begin()
        if event == "league":
            from audit import bracket

            results = bracket()
            roster = {p.name: p for p in lineup}
            players = [roster[row["winner"]] for row in results if row["match"].startswith("r2-")]
            await boards(session, rules_for(players, 4, "Semifinalist league"), "league")
            return
        champion = await qualify(session, lineup, 3, 1)
        LOG.info("Champion %s", champion.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("event", choices=("check", "cup", "league"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with FileLock(OUTPUT / ".lock", timeout=0):
        asyncio.run(run(parser.parse_args().event))
