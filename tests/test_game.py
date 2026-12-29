import asyncio
from collections import Counter
from pathlib import Path

import chess
import pytest
from pydantic import ValidationError

from chess_eval.config import Bot, Opening, Player, Tournament, schedule
from chess_eval.game import play, replay, valid_move
from chess_eval.gateway import Reply, Trace
from chess_eval.scores import standings

FIELD: list[Player] = [Bot(name="North", kind="checks"), Bot(name="South", kind="random")]


def tournament(**kwargs):
    return Tournament(name="Test", players=FIELD, **kwargs)


def script(*moves):
    sequence = iter(moves)

    async def choose(board, attempt):
        return Reply(next(sequence), trace=Trace(tokens=10))

    return choose


def match(rules, white, black):
    return asyncio.run(play(rules, schedule(rules)[0], {"North": white, "South": black}))


def test_all_ordered_pairs_per_opening_and_repeat():
    rules = Tournament.load(Path("config/demo.toml")).model_copy(update={"repeats": 3})
    games = schedule(rules)
    assert len(games) == rules.game_count == 36
    assert [g.number for g in games] == list(range(1, 37))
    assert all(g.white != g.black for g in games)
    assert len({(g.white, g.black, g.opening.name, g.repeat) for g in games}) == 36
    assert Counter(g.white for g in games) == Counter(g.black for g in games)


@pytest.mark.parametrize("moves", [["0000"], ["e2e5"], ["f2f3", "e7e5", "g2g4", "d8h4"]])
def test_opening_must_be_playable(moves):
    with pytest.raises(ValidationError):
        tournament(openings=[Opening(name="Invalid", moves=moves)])


@pytest.mark.parametrize(
    "field,value",
    [
        ("attempts", 0),
        ("seed", "12"),
        ("max_plies", 0),
        ("players", [FIELD[0], FIELD[0]]),
        ("players", [FIELD[0]]),
        ("unexpected", True),
        ("timeout_seconds", float("inf")),
        ("players", [FIELD[0], {"name": "<script>", "kind": "random"}]),
    ],
)
def test_reject_bad_config(field, value):
    with pytest.raises(ValidationError):
        Tournament.model_validate({"name": "Benchmark", "players": FIELD, field: value})


@pytest.mark.parametrize("response", ["0000", "e2e5", "1. e4", "e2e4 e7e5", "g1f3!", "e7e5", ""])
def test_reject_invalid_output(response):
    assert valid_move(chess.Board(), response) is None


def test_special_moves():
    assert valid_move(chess.Board(), "  e2e4\n") == "e2e4"
    board = chess.Board("8/1P6/8/8/8/8/6k1/4K3 w - - 0 1")
    assert valid_move(board, "b7b8n") == "b7b8n"
    assert valid_move(board, "b7b8") is None
    board = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    assert valid_move(board, "e1g1") == "e1g1"
    assert valid_move(board, "e1h1") is None


def test_mate_at_limit_has_priority_and_black_gets_point():
    rules = tournament(max_plies=4)
    game = match(rules, script("f2f3", "g2g4"), script("e7e5", "d8h4"))
    assert (game.result, game.reason) == ("0-1", "checkmate")
    assert replay(rules, game.fixture, game).is_checkmate()
    leader, other = standings(rules, [game])
    assert (leader.name, leader.points, other.losses) == ("South", 1, 1)


def test_forfeit_budget_resets_each_turn_and_response_is_redacted():
    rules = tournament(attempts=2)
    game = match(rules, script("garbage", "e2e4", "e1e5", "g1f3"), script("e7e5", "a1a3", "0000"))
    assert (game.result, game.reason) == ("1-0", "forfeit")
    assert "garbage" not in game.model_dump_json()
    winner, loser = standings(rules, [game])
    assert (winner.invalid, winner.turns, winner.first_legal, winner.legal_percent) == (2, 2, 0, 50)
    assert (loser.invalid, loser.first_legal, loser.forfeits, loser.tokens) == (2, 1, 1, 30)


def test_black_to_move_after_opening():
    rules = tournament(openings=[Opening(name="King pawn", moves=["e2e4"])], max_plies=1)
    game = match(rules, script(), script("e7e5"))
    assert game.attempts[0].player == "South"
    assert game.reason == "ply_limit"
    assert [row.points for row in standings(rules, [game])] == [0.5, 0.5]


def test_automatic_repetition():
    game = match(tournament(), script(*(["g1f3", "f3g1"] * 4)), script(*(["g8f6", "f6g8"] * 4)))
    assert (game.reason, game.result) == ("fivefold_repetition", "1/2-1/2")


def test_truncated_completion_counts_against_budget():
    async def truncated(board, attempt):
        return Reply("e2e4", trace=Trace(truncated=True))

    rules = tournament(attempts=1)
    game = match(rules, truncated, script())
    assert game.reason == "forfeit" and game.result == "0-1"
    loser = standings(rules, [game])[1]
    assert loser.truncated == loser.invalid == 1
