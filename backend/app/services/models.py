"""Chooses which language model may answer a request."""

import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import llm
from app.core.config import Settings
from app.core.resources import Resources
from app.models.platform import ModelProvider, ModelRegistry

# Providers that run on our own hardware, so content never leaves it.
LOCAL = frozenset({"ollama"})
_FAILURES: dict[str, tuple[int, float]] = {}  # provider -> (consecutive failures, retry at)
BREAKER_THRESHOLD, BREAKER_SECONDS = 5, 30.0


def available(settings: Settings, provider: str) -> bool:
    if provider == "ollama":
        return True
    if provider == "openai":
        return settings.openai_api_key is not None
    if provider == "anthropic":
        return settings.anthropic_api_key is not None
    return False


def report(provider: str, ok: bool) -> None:
    """Stop calling a provider for a while after repeated failures."""
    if ok:
        _FAILURES.pop(provider, None)
        return
    count = _FAILURES.get(provider, (0, 0.0))[0] + 1
    wait = time.monotonic() + BREAKER_SECONDS if count >= BREAKER_THRESHOLD else 0.0
    _FAILURES[provider] = (count, wait)


async def candidates(
    db: AsyncSession, settings: Settings, local_only: bool
) -> list[tuple[ModelRegistry, str]]:
    """Usable chat models, best first: the tenant's default, its other active models, then
    the platform's. Row-level security limits the rows to the tenant's own and shared ones."""
    rows = await db.execute(
        select(ModelRegistry, ModelProvider.name)
        .join(ModelProvider, ModelProvider.id == ModelRegistry.provider_id)
        .where(
            ModelRegistry.purpose == "chat",
            ModelRegistry.status == "active",
            ModelProvider.enabled,
        )
        .order_by(
            ModelRegistry.tenant_id.nulls_last(),
            ModelRegistry.is_default.desc(),
            ModelRegistry.model_name,
        )
    )
    now = time.monotonic()
    return [
        (model, provider)
        for model, provider in rows
        if available(settings, provider)
        and (not local_only or provider in LOCAL)
        and _FAILURES.get(provider, (0, 0.0))[1] <= now
    ]


def provider_for(res: Resources, name: str) -> llm.LLMProvider:
    if res.llm is not None:  # tests
        return res.llm  # type: ignore[no-any-return]
    settings = res.settings
    if name == "ollama":
        return llm.Ollama(settings.ollama_url, settings.llm_context_window)
    if name == "openai" and settings.openai_api_key:
        return llm.OpenAICompatible(settings.openai_url, settings.openai_api_key.get_secret_value())
    if name == "anthropic" and settings.anthropic_api_key:
        return llm.Claude(settings.anthropic_api_key.get_secret_value())
    raise llm.LLMError(f"provider {name} is not configured")
