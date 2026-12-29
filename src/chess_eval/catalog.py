"""Resolve the requested benchmark field against one public OpenRouter snapshot."""

import asyncio

import httpx
from pydantic import BaseModel, Field

from .config import MODEL_ID, Tournament
from .gateway import OPENROUTER, UnavailableError, fetch


class Architecture(BaseModel):
    input_modalities: list[str]
    output_modalities: list[str]


class Reasoning(BaseModel):
    supported_efforts: list[str] | None = None


class Provider(BaseModel):
    max_completion_tokens: int | None = None


class Entry(BaseModel):
    id: str
    canonical_slug: str
    created: int
    architecture: Architecture
    supported_parameters: list[str]
    reasoning: Reasoning | None = None
    top_provider: Provider

    def compatible(self) -> bool:
        return (
            MODEL_ID.fullmatch(self.id) is not None
            and MODEL_ID.fullmatch(self.canonical_slug) is not None
            and "text" in self.architecture.input_modalities
            and self.architecture.output_modalities == ["text"]
            and "max_tokens" in self.supported_parameters
            and not self.id.endswith(":batch")
        )

    def validate_settings(self, rules: Tournament) -> None:
        limit = self.top_provider.max_completion_tokens
        if limit and rules.max_tokens > limit:
            raise UnavailableError(f"{self.id} output limit is {limit} tokens")
        if rules.temperature is not None and "temperature" not in self.supported_parameters:
            raise UnavailableError(f"{self.id} does not advertise temperature control")
        effort = rules.reasoning_effort
        if effort:
            levels = self.reasoning.supported_efforts if self.reasoning else None
            if "reasoning" not in self.supported_parameters or (levels and effort not in levels):
                raise UnavailableError(f"{self.id} does not support reasoning effort {effort}")


class Catalog(BaseModel):
    data: list[Entry] = Field(min_length=1)


async def catalog() -> dict[str, Entry]:
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        request = client.build_request(
            "GET", OPENROUTER + "/models", headers={"Accept-Encoding": "identity"}
        )
        result = await fetch(client, request, Catalog, "OpenRouter catalog", 15, 8_000_000)
    return {entry.id: entry for entry in result.data if entry.compatible()}


def revisions(rules: Tournament) -> dict[str, str]:
    if not rules.hosted:
        return {}
    available = asyncio.run(catalog())
    resolved = {}
    for player in rules.hosted:
        entry = available.get(player.model)
        if not entry:
            raise UnavailableError(f"Missing or incompatible OpenRouter ID: {player.model}")
        entry.validate_settings(rules)
        if player.revision and entry.canonical_slug != player.revision:
            raise UnavailableError(
                f"{player.model} revision changed to {entry.canonical_slug}. "
                "Review the lineup before starting a new run."
            )
        resolved[player.model] = entry.canonical_slug
    return resolved
