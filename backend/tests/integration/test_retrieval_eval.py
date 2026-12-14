"""Golden-set evaluation with the real embedding model. Opt in with EAP_EVAL=1 (`make eval`).

Loads evaluation/datasets/corpus.jsonl through real ingestion into a fresh tenant, asks every
question as its persona and writes evaluation/reports/retrieval.{md,json}.
EAP_EVAL_RERANK=1 also measures reranking (the model server downloads the model).
EAP_EVAL_SET=large uses the generated 500-document, 1,000-question set
(evaluation/datasets/generate_large.py): thresholds are chosen on its val split and every
number is reported on its test split, which nothing was tuned on.
"""

import io
import json
import os
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Any

import pytest
from fastapi import UploadFile
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.retrieval import engine
from app.ai.retrieval.rerank import HttpReranker
from app.ai.retrieval.types import Config
from app.core.context import RequestContext
from app.core.resources import Resources
from app.domain.principals import subject_principals
from app.evaluation import retrieval as metrics
from app.models.identity import Department, Role, Tenant, User, UserRole
from app.models.platform import OutboxEvent
from app.schemas.documents import AclEntry
from app.services import documents
from app.services.audit import Client
from tests.integration.conftest import Database, Roles
from tests.integration.test_auth_api import _settings
from tests.integration.test_ingestion_pipeline import drain

pytestmark = pytest.mark.skipif("EAP_EVAL" not in os.environ, reason="evaluation is opt-in")

ROOT = Path(os.environ.get("EAP_EVAL_DIR", Path(__file__).parents[3] / "evaluation"))
LARGE = os.environ.get("EAP_EVAL_SET") == "large"
CORPUS, GOLDEN = (
    ("corpus_large.jsonl", "golden_large.jsonl") if LARGE else ("corpus.jsonl", "golden_v1.jsonl")
)
REPORT = "retrieval_large" if LARGE else "retrieval"
# persona -> (department, clearance)
PERSONAS = {
    "employee": ("OPS", 1),
    "hr": ("HR", 3),
    "finance": ("FIN", 2),
    "engineer": ("ENG", 1),
    "legal": ("LEG", 2),
    "sales": ("SAL", 1),
}
DEPARTMENTS = ("OPS", "HR", "FIN", "ENG", "LEG", "SAL")


def rows(name: str) -> list[dict[str, Any]]:
    lines = (ROOT / "datasets" / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


@dataclass
class World:
    subjects: dict[str, RequestContext]
    keys: dict[uuid.UUID, str]


async def build(res: Resources, roles: Roles, monkeypatch: pytest.MonkeyPatch) -> World:
    marker = uuid.uuid4().hex[:8]
    async with async_sessionmaker(roles.platform, expire_on_commit=False)() as db, db.begin():
        await db.execute(delete(OutboxEvent))
        tenant = Tenant(slug=f"eval-{marker}", name="Evaluation")
        db.add(tenant)
        await db.flush()
        departments = {c: Department(tenant_id=tenant.id, name=c, code=c) for c in DEPARTMENTS}
        db.add_all(departments.values())
        await db.flush()
        role = await db.scalar(
            select(Role.id).where(Role.name == "employee", Role.tenant_id.is_(None))
        )
        users = {}
        for name, (code, clearance) in PERSONAS.items():
            user = User(
                tenant_id=tenant.id,
                email=f"{name}@{marker}.example",
                display_name=name,
                status="active",
                department_id=departments[code].id,
                clearance_level=clearance,
            )
            db.add(user)
            await db.flush()
            db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role))
            users[name] = user

    def context(user: User) -> RequestContext:
        return RequestContext(
            tenant_id=user.tenant_id,
            user_id=user.id,
            clearance=user.clearance_level,
            department_id=user.department_id,
            principals=subject_principals(user.id, user.department_id, [], []),
            request_id="eval",
            session_id=uuid.uuid4(),
            mfa_state="ok",
            email=user.email,
            display_name=user.display_name,
            locale="en",
            roles=frozenset(),
            permissions=frozenset(),
        )

    subjects = {name: context(user) for name, user in users.items()}
    # The uploader belongs to no persona, so ownership grants nobody extra access.
    async with async_sessionmaker(roles.platform, expire_on_commit=False)() as db, db.begin():
        owner = User(
            tenant_id=tenant.id,
            email=f"loader@{marker}.example",
            display_name="loader",
            status="active",
            clearance_level=3,
        )
        db.add(owner)
        await db.flush()
    keys = {}
    for item in rows(CORPUS):
        acl = []
        for entry in item["acl"]:
            if entry == "everyone":
                acl.append(AclEntry(principal_type="tenant", principal_id=None))
            else:
                code = entry.removeprefix("dept:")
                acl.append(AclEntry(principal_type="department", principal_id=departments[code].id))
        new = documents.NewDocument(
            title=item["title"],
            classification=item["classification"],
            department_id=departments[item["department"]].id if item["department"] else None,
            document_type=item["document_type"],
            acl=acl,
            effective_date=date.fromisoformat(item["effective_date"])
            if item["effective_date"]
            else None,
            expiry_date=date.fromisoformat(item["expiry_date"]) if item["expiry_date"] else None,
        )
        file = UploadFile(io.BytesIO(item["body"].encode()), filename=f"{item['key']}.md")
        accepted = await documents.accept(res, context(owner), Client(None, None, None), file, new)
        keys[accepted.id] = item["key"]
    await drain(res, monkeypatch)
    return World(subjects, keys)


def allowed(persona: str) -> set[str]:
    """Worked out from the corpus alone, independently of the code under test."""
    department, clearance = PERSONAS[persona]
    return {
        d["key"]
        for d in rows(CORPUS)
        if d["classification"] <= clearance
        and ("everyone" in d["acl"] or f"dept:{department}" in d["acl"])
    }


async def evaluate(res: Resources, world: World, config: Config, reranker: Any) -> dict[str, Any]:
    cases, unauthorized = [], 0
    for case in rows(GOLDEN):
        result = await engine.retrieve(
            res,
            world.subjects[case["persona"]],
            case["question"],
            config=config,
            as_of=date.fromisoformat(case["as_of"]) if case["as_of"] else date(2026, 12, 1),
            reranker=reranker,
        )
        found = [(world.keys[c.document_id], c.section[-1]) for c in result.candidates]
        ranked = list(dict.fromkeys(found))
        leaked = {k for k, _ in found} - allowed(case["persona"])
        unauthorized += len(leaked)
        entry: dict[str, Any] = {
            "id": case["id"],
            "split": case.get("split", "test"),
            "category": case["category"],
            "sufficient": result.sufficient_evidence,
            "abstain": case["must_abstain"],
            "forbidden": sorted({k for k, _ in found} & set(case["must_not_retrieve"])),
            "top_score": result.candidates[0].score if result.candidates else 0.0,
            "similarity": max((c.vector_score or 0 for c in result.candidates), default=0.0),
            "latency_ms": result.timings_ms["total"],
        }
        if case["expected"]:
            relevant = {tuple(e.split("#", 1)) for e in case["expected"]}
            entry |= {
                "recall5": metrics.recall_at(ranked, relevant, 5),
                "precision5": metrics.precision_at(ranked, relevant, 5),
                "mrr": metrics.reciprocal_rank(ranked, relevant),
                "ndcg10": metrics.ndcg_at(ranked, relevant, 10),
                "missed": [f"{d}#{s}" for d, s in relevant - set(ranked[:5])],
            }
        cases.append(entry)

    def average(name: str, group: list[dict[str, Any]]) -> float:
        values = [c[name] for c in group if name in c]
        return round(mean(values), 3) if values else 0.0

    categories = sorted({c["category"] for c in cases if "recall5" in c})
    must_abstain = [c for c in cases if c["abstain"]]
    answerable = [c for c in cases if "recall5" in c]
    latencies = sorted(c["latency_ms"] for c in cases)
    return {
        "recall5": average("recall5", cases),
        "precision5": average("precision5", cases),
        "mrr": average("mrr", cases),
        "ndcg10": average("ndcg10", cases),
        "by_category": {
            k: average("recall5", [c for c in cases if c["category"] == k]) for k in categories
        },
        "unauthorized": unauthorized,
        "forbidden_hits": sum(len(c["forbidden"]) for c in cases),
        "abstained_correctly": round(mean(not c["sufficient"] for c in must_abstain), 3),
        "answered_correctly": round(mean(c["sufficient"] for c in answerable), 3),
        "p95_ms": latencies[int(0.95 * (len(latencies) - 1))],
        "cases": cases,
    }


def summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    def average(name: str) -> float:
        values = [c[name] for c in cases if name in c]
        return round(mean(values), 3) if values else 0.0

    categories = sorted({c["category"] for c in cases if "recall5" in c})
    return {
        "questions": len(cases),
        "recall5": average("recall5"),
        "precision5": average("precision5"),
        "mrr": average("mrr"),
        "ndcg10": average("ndcg10"),
        "by_category": {
            k: round(mean(c["recall5"] for c in cases if c["category"] == k and "recall5" in c), 3)
            for k in categories
        },
        "forbidden_hits": sum(len(c["forbidden"]) for c in cases),
    }


def abstention(cases: list[dict[str, Any]], field: str, threshold: float) -> dict[str, float]:
    """Abstain when the best score is below the threshold: how often that is right."""
    labelled = [c for c in cases if "recall5" in c or c["abstain"]]
    predicted = [c for c in labelled if c[field] < threshold]
    should = [c for c in labelled if c["abstain"]]
    hits = sum(c["abstain"] for c in predicted)
    return {
        "threshold": threshold,
        "precision": round(hits / len(predicted), 3) if predicted else 0.0,
        "recall": round(hits / len(should), 3) if should else 0.0,
    }


def best_threshold(
    report: dict[str, Any], field: str, split: str | None = None
) -> tuple[float, float]:
    """The cut-off that best separates answerable from unanswerable questions."""
    labelled = [
        (c[field], "recall5" in c)
        for c in report["cases"]
        if ("recall5" in c or c["abstain"]) and (split is None or c["split"] == split)
    ]
    positives = sum(label for _, label in labelled)
    best = (0.0, 0.0)
    for threshold in sorted({s for s, _ in labelled}):
        true = sum(label for s, label in labelled if s >= threshold)
        chosen = sum(s >= threshold for s, _ in labelled)
        f1 = 2 * true / (chosen + positives) if chosen + positives else 0.0
        if f1 > best[1]:
            best = (round(threshold, 4), round(f1, 3))
    return best


async def test_golden_set(
    database: Database, roles: Roles, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(database, embedding_provider="http", rerank_timeout_seconds=600)
    res = Resources(settings)
    try:
        await res.redis.flushdb()
        world = await build(res, roles, monkeypatch)
        runs: dict[str, tuple[Config, Any]] = {
            "vector only": (Config(strategy="vector"), None),
            "keyword only": (Config(strategy="keyword"), None),
            "hybrid, RRF": (Config(fusion="rrf"), None),
            "hybrid, weighted 0.6": (Config(alpha=0.6), None),
            "hybrid, weighted 0.8 (default)": (Config(), None),
        }
        if os.environ.get("EAP_EVAL_RERANK"):
            reranker = HttpReranker(settings)
            runs["hybrid + rerank top 10"] = (Config(rerank_top_n=10), reranker)
            runs["hybrid + rerank top 30"] = (Config(), reranker)
        reports = {
            name: await evaluate(res, world, config, scorer)
            for name, (config, scorer) in runs.items()
        }
    finally:
        await res.close()

    lines = [
        "# Retrieval evaluation",
        "",
        f"{len(rows(CORPUS))} documents, {len(rows(GOLDEN))} questions"
        + (" (generated; all splits below, held-out test split at the end)." if LARGE else "."),
        "",
        "| Configuration | Recall@5 | MRR | nDCG@10 | Unauthorized | Superseded hits | p95 ms |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, r in reports.items():
        lines.append(
            f"| {name} | {r['recall5']} | {r['mrr']} | {r['ndcg10']} | {r['unauthorized']} "
            f"| {r['forbidden_hits']} | {r['p95_ms']} |"
        )
    lines += ["", "## Recall@5 by category", "", "| Category | " + " | ".join(reports) + " |"]
    lines.append("|---" * (len(reports) + 1) + "|")
    for category in reports["vector only"]["by_category"]:
        values = " | ".join(str(r["by_category"][category]) for r in reports.values())
        lines.append(f"| {category} | {values} |")
    lines += ["", "## Knowing when there is no answer", ""]
    for name, r in reports.items():
        field = "top_score" if "rerank" in name else "similarity"
        threshold, f1 = best_threshold(r, field)
        lines.append(
            f"- {name}: abstains correctly {r['abstained_correctly']}, answers when it should "
            f"{r['answered_correctly']}; best {field} threshold {threshold} (F1 {f1})."
        )
    default = reports["hybrid, weighted 0.8 (default)"]
    lines += ["", "## Misses of the default configuration", ""]
    misses = [f"- {c['id']}: {', '.join(c['missed'])}" for c in default["cases"] if c.get("missed")]
    lines += misses[:40] + (
        [f"- ... and {len(misses) - 40} more (see the JSON report)"] if len(misses) > 40 else []
    )
    if LARGE:
        lines += ["", "## Held-out test split (thresholds chosen on val)", ""]
        lines += [
            "| Configuration | Recall@5 | Precision@5 | MRR | nDCG@10 "
            "| Abstain precision | Abstain recall |"
        ]
        lines += ["|---|---|---|---|---|---|---|"]
        for name, r in reports.items():
            field = "top_score" if "rerank" in name else "similarity"
            threshold, _ = best_threshold(r, field, "val")
            test = [c for c in r["cases"] if c["split"] == "test"]
            s, a = summary(test), abstention(test, field, threshold)
            r["test"] = s | {"abstention": a}
            lines.append(
                f"| {name} | {s['recall5']} | {s['precision5']} | {s['mrr']} | {s['ndcg10']} "
                f"| {a['precision']} | {a['recall']} |"
            )
        default_test = reports["hybrid, weighted 0.8 (default)"]["test"]
        lines += [
            "",
            "Recall@5 on test by category (default): "
            + ", ".join(f"{k} {v}" for k, v in default_test["by_category"].items()),
        ]
    out = ROOT / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{REPORT}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / f"{REPORT}.json").write_text(json.dumps(reports, indent=1), encoding="utf-8")
    print("\n" + "\n".join(lines))

    for r in reports.values():
        assert r["forbidden_hits"] == 0
    assert all(r["unauthorized"] == 0 for r in reports.values())
    if LARGE:  # a measurement at scale; quality floors are set on the hand-written golden set
        return
    assert default["recall5"] >= 0.90 and default["mrr"] >= 0.80
    assert min(default["by_category"].values()) >= 0.75
