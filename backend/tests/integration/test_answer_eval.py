"""Golden-set answers with the real embedding and chat models. Opt in with EAP_EVAL_ANSWERS=1.

Asks every question through the chat service as its persona and writes
evaluation/reports/answers.{md,json}. Questions asked "as of" a past date are left to the
retrieval evaluation, because chat always answers as of today.

The checks are mechanical: expected facts appear, citations point at an expected document,
nothing unreadable is cited. They do not judge wording or completeness.
"""

import asyncio
import json
import os
from statistics import mean
from typing import Any

import pytest
from sqlalchemy import select

from app.core.db import tenant_session
from app.core.resources import Resources
from app.models.conversations import Citation, Conversation, Message
from app.services import chat
from app.services.audit import Client
from tests.integration.conftest import Database, Roles
from tests.integration.test_auth_api import _settings
from tests.integration.test_retrieval_eval import ROOT, World, allowed, build, rows

pytestmark = pytest.mark.skipif("EAP_EVAL_ANSWERS" not in os.environ, reason="evaluation is opt-in")


async def ask(res: Resources, world: World, case: dict[str, Any]) -> dict[str, Any]:
    ctx = world.subjects[case["persona"]]
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        conversation = Conversation(tenant_id=ctx.tenant_id, user_id=ctx.user_id)
        db.add(conversation)
        await db.flush()
        thread = conversation.id
    message_id = await chat.start(
        res, ctx, Client(None, None, None), thread, case["question"], case["id"]
    )
    await asyncio.gather(*res.tasks)
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        message = await db.get(Message, message_id)
        assert message is not None
        cited = await db.scalars(
            select(Citation.document_id).where(Citation.message_id == message_id)
        )
        keys = sorted({world.keys[d] for d in cited})
        return {
            "id": case["id"],
            "category": case["category"],
            "must_abstain": case["must_abstain"],
            "status": message.status,
            "reason": message.abstention_reason,
            "answer": message.content,
            "cited": keys,
            "expected": sorted({e.split("#")[0] for e in case["expected"]}),
            "leaked": sorted(set(keys) - allowed(case["persona"])),
            "facts_ok": all(
                any(option.lower() in message.content.lower() for option in fact.split("|"))
                for fact in case["facts"]
            ),
            "latency_ms": message.latency_ms,
        }


def share(values: list[bool]) -> float:
    return round(mean(values), 3) if values else 0.0


async def test_golden_answers(
    database: Database, roles: Roles, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(
        database,
        embedding_provider="http",
        ollama_url=os.environ.get("EAP_OLLAMA_URL", "http://localhost:11434"),
    )
    res = Resources(settings)
    try:
        await res.redis.flushdb()
        world = await build(res, roles, monkeypatch)
        monkeypatch.setattr(chat, "STALE_SECONDS", 900)
        cases = [await ask(res, world, c) for c in rows("golden_v1.jsonl") if c["as_of"] is None]
    finally:
        await res.close()

    answerable = [c for c in cases if not c["must_abstain"]]
    unanswerable = [c for c in cases if c["must_abstain"]]
    answered = [c for c in answerable if c["status"] == "complete"]
    latencies = sorted(c["latency_ms"] for c in cases)
    summary = {
        "questions": len(cases),
        "abstained when it should": share([c["status"] == "abstained" for c in unanswerable]),
        "answered when it should": share([c["status"] == "complete" for c in answerable]),
        "answers with every expected fact": share([c["facts_ok"] for c in answered]),
        "answers citing only expected documents": share(
            [bool(c["cited"]) and set(c["cited"]) <= set(c["expected"]) for c in answered]
        ),
        "answers citing an expected document": share(
            [bool(set(c["cited"]) & set(c["expected"])) for c in answered]
        ),
        "unreadable documents cited": sum(len(c["leaked"]) for c in cases),
        "failed": sum(c["status"] == "failed" for c in cases),
        "median latency ms": latencies[len(latencies) // 2],
        "p95 latency ms": latencies[int(0.95 * (len(latencies) - 1))],
    }
    lines = ["# Answer evaluation", "", "Model: llama3.2:3b via Ollama.", ""]
    lines += ["| Measure | Result |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in summary.items()]
    lines += ["", "## Cases that did not behave as expected", ""]
    for c in cases:
        good = (
            c["status"] == "abstained"
            if c["must_abstain"]
            else c["status"] == "complete" and c["facts_ok"]
        )
        if not good:
            answer = " ".join(c["answer"].split())[:200]
            lines.append(f"- {c['id']} ({c['status']}, {c['reason']}): {answer}")
    out = ROOT / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / "answers.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "answers.json").write_text(
        json.dumps({"summary": summary, "cases": cases}, indent=1, ensure_ascii=False),
        encoding="utf-8",
    )
    print("\n" + "\n".join(lines))
    assert summary["unreadable documents cited"] == 0 and summary["failed"] == 0
