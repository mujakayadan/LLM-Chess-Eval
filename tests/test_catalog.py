import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import chess
import httpx
import pytest

from chess_eval.catalog import Entry, revisions
from chess_eval.cli import main, preview
from chess_eval.config import Tournament
from chess_eval.gateway import Gateway, UnavailableError


def entry(identifier):
    return {
        "id": identifier,
        "created": 1,
        "canonical_slug": identifier + "-revision",
        "top_provider": {"max_completion_tokens": 10000},
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["reasoning", "max_tokens"],
    }


def test_catalog_discovery_is_anonymous_and_filters_models(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    monkeypatch.setattr(sys, "argv", ["chess-eval", "models", "FAMILY"])
    image = entry("family/image")
    image["architecture"]["output_modalities"].append("image")
    entries = [
        entry("family/a"),
        entry("another/b"),
        image,
        entry("family/invalid\ntext"),
        {**entry("family/c"), "supported_parameters": ["temperature"]},
    ]

    async def send(self, request, **kwargs):
        assert request.method == "GET"
        assert str(request.url) == "https://openrouter.ai/api/v1/models"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"data": entries}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert main() == 0
    assert capsys.readouterr().out == "family/a family/a-revision\n"


def test_plan_checks_hosted_players_once_and_only_on_request(monkeypatch):
    lookup = AsyncMock(return_value={})
    monkeypatch.setattr("chess_eval.catalog.catalog", lookup)
    rules = Tournament.load(Path("config/frontier.toml"))
    preview(rules)
    preview(Tournament.load(Path("config/demo.toml")), check_models=True)
    lookup.assert_not_called()
    with pytest.raises(UnavailableError, match="Missing or incompatible"):
        preview(rules, check_models=True)
    lookup.assert_awaited_once()


def test_hosted_players_share_one_gateway(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    rules = Tournament.load(Path("config/frontier.toml")).model_copy(
        update={"requests_per_minute": 6000}
    )
    ids = []

    def reply(request):
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer placeholder"
        body = json.loads(request.content)
        assert "temperature" not in body
        assert body["reasoning"] == {"effort": "high", "exclude": True}
        assert body["provider"] == {"require_parameters": True}
        ids.append(body["model"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "e2e4"}}]})

    async def play():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            gateway = Gateway(rules, client)
            for player in rules.hosted[:2]:
                await gateway.query(player, chess.Board(), 1)
            assert list(gateway.next_request) == ["openrouter"]

    asyncio.run(play())
    assert ids == [player.model for player in rules.hosted[:2]]


def test_rejects_unsupported_settings_and_changed_revision(monkeypatch):
    rules = Tournament.load(Path("config/frontier.toml"))
    entries = {
        player.model: Entry.model_validate(
            {**entry(player.model), "canonical_slug": player.revision}
        )
        for player in rules.hosted
    }
    monkeypatch.setattr("chess_eval.catalog.catalog", AsyncMock(return_value=entries))
    assert revisions(rules) == {player.model: player.revision for player in rules.hosted}
    with pytest.raises(UnavailableError, match="temperature"):
        revisions(rules.model_copy(update={"temperature": 0.0}))
    with pytest.raises(UnavailableError, match="output limit"):
        revisions(rules.model_copy(update={"max_tokens": 12000}))
    first = rules.hosted[0]
    entries[first.model] = Entry.model_validate(
        {**entry(first.model), "reasoning": {"supported_efforts": ["low"]}}
    )
    with pytest.raises(UnavailableError, match="reasoning effort"):
        revisions(rules)
    entries[first.model] = Entry.model_validate(entry(first.model))
    with pytest.raises(UnavailableError, match="revision changed"):
        revisions(rules)
