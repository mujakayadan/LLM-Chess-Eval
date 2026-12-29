import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import chess
import httpx
import pytest

from chess_eval.cli import main, preview
from chess_eval.config import Tournament
from chess_eval.gateway import Gateway, Unavailable


def entry(identifier):
    return {
        "id": identifier,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["temperature", "max_tokens"],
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
        {**entry("family/c"), "supported_parameters": ["max_tokens"]},
    ]

    async def send(self, request, **kwargs):
        assert request.method == "GET"
        assert str(request.url) == "https://openrouter.ai/api/v1/models"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"data": entries}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert main() == 0
    assert capsys.readouterr().out == "family/a\n"


def test_plan_checks_hosted_players_once_and_only_on_request(monkeypatch):
    lookup = AsyncMock(return_value=set())
    monkeypatch.setattr("chess_eval.cli.catalog", lookup)
    rules = Tournament.load(Path("config/models.toml"))
    preview(rules)
    preview(Tournament.load(Path("config/demo.toml")), check_models=True)
    lookup.assert_not_called()
    with pytest.raises(Unavailable, match="openai/gpt-4o-mini"):
        preview(rules, check_models=True)
    lookup.assert_awaited_once()


def test_hosted_players_share_one_gateway(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "placeholder")
    rules = Tournament.load(Path("config/models.toml")).model_copy(
        update={"requests_per_minute": 6000}
    )
    ids = []

    def reply(request):
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer placeholder"
        ids.append(json.loads(request.content)["model"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "e2e4"}}]})

    async def play():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            gateway = Gateway(rules, client)
            for player in rules.players[:2]:
                await gateway.query(player, chess.Board(), 1)
            assert list(gateway.next_request) == ["openrouter"]

    asyncio.run(play())
    assert ids == ["openai/gpt-4o-mini", "google/gemini-2.5-flash-lite"]
