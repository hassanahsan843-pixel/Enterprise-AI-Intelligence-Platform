from types import SimpleNamespace

from app.ai import routing


def model(name: str, tier: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(model_name=name, params={"tier": tier} if tier else {})


def test_lookups_are_easy_and_analysis_is_hard() -> None:
    assert routing.tier_for("How much annual leave do I get?", 1) == "fast"
    assert routing.tier_for("Who approves travel?", 4) == "fast"
    hard = "Compare the 2025 and 2026 travel policies and explain why the limits differ."
    assert routing.tier_for(hard, 2) == "strong"
    assert routing.difficulty("", 0) == 0


def test_routing_reorders_but_never_drops_a_model() -> None:
    usable = [(model("default"), "ollama"), (model("big", "strong"), "ollama"),
              (model("small", "fast"), "ollama")]  # fmt: skip
    fast = [m.model_name for m, _ in routing.route(usable, "fast")]
    strong = [m.model_name for m, _ in routing.route(usable, "strong")]
    assert fast == ["small", "default", "big"]
    assert strong == ["big", "default", "small"]
    # Without tiers the order (tenant default first) is unchanged.
    plain = [(model("a"), "ollama"), (model("b"), "openai")]
    assert routing.route(plain, "strong") == plain


def test_a_misspelt_tier_is_refused() -> None:
    import uuid

    import pytest
    from pydantic import ValidationError

    from app.schemas.admin import ModelWrite

    base = {"purpose": "chat", "provider_id": str(uuid.uuid4()), "model_name": "m", "version": "1"}
    assert (
        ModelWrite.model_validate({**base, "params": {"tier": "strong"}}).params["tier"] == "strong"
    )
    with pytest.raises(ValidationError):
        ModelWrite.model_validate({**base, "params": {"tier": "Fast"}})
