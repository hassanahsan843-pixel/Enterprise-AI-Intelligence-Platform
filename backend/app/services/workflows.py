"""Running document and data workflows in a worker, with the starter's own permissions.

A run reads only what its owner can read at the time it runs, and a report is checked again
every time it is exported.
"""

import io
import uuid
from datetime import date
from typing import Any
from uuid import UUID

import docx
import openpyxl
import structlog
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import workflows as core
from app.core import reliability
from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.models.documents import Chunk, Document
from app.models.identity import User
from app.models.platform import OutboxEvent
from app.models.workflows import Approval, WorkflowRun
from app.services import analytics, audit, permissions, sessions
from app.services.audit import Client

log = structlog.get_logger()
MAX_DOCUMENTS = 10
MAX_PASSAGES = 400  # per document
CANCELLABLE = ("pending", "running", "waiting_approval")


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Documents(_Input):
    document_ids: list[UUID]

    @model_validator(mode="after")
    def ids_are_distinct(self) -> "_Documents":
        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("Each document may be chosen once")
        return self


class CompareInput(_Documents):
    document_ids: list[UUID] = Field(min_length=2, max_length=2)


class DocumentsInput(_Documents):
    document_ids: list[UUID] = Field(min_length=1, max_length=MAX_DOCUMENTS)


class ContradictionInput(_Documents):
    document_ids: list[UUID] = Field(min_length=2, max_length=MAX_DOCUMENTS)


class ReportSection(_Input):
    type: str = Field(pattern="^(compare|summarize|analytics|contradiction_check)$")
    input: dict[str, Any]


class ReportInput(_Input):
    title: str = Field(min_length=1, max_length=200)
    sections: list[ReportSection] = Field(min_length=1, max_length=5)
    distribution: str = Field("internal", pattern="^(internal|external)$")

    @model_validator(mode="after")
    def sections_are_valid(self) -> "ReportInput":
        for section in self.sections:
            INPUTS[section.type].model_validate(section.input)
        return self


INPUTS: dict[str, type[BaseModel]] = {
    "compare": CompareInput,
    "summarize": DocumentsInput,
    "contradiction_check": ContradictionInput,
    "analytics": analytics.AnalyticsQuery,
    "report": ReportInput,
}


def _parts(kind: str, data: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    if kind == "report":
        return [(s["type"], s["input"]) for s in data["sections"]]
    return [(kind, data)]


def document_ids(kind: str, data: dict[str, Any]) -> list[UUID]:
    return [UUID(i) for _, part in _parts(kind, data) for i in part.get("document_ids", [])]


async def _require_readable(db: AsyncSession, ctx: RequestContext, ids: list[UUID]) -> None:
    if set(ids) - await permissions.filter_documents(db, ctx, ids):
        raise HTTPException(404, "Document not found")


async def create(
    db: AsyncSession, ctx: RequestContext, client: Client, kind: str, data: dict[str, Any]
) -> WorkflowRun:
    try:
        parsed = INPUTS[kind].model_validate(data).model_dump(mode="json")
    except ValidationError as exc:
        fields = ", ".join(".".join(map(str, e["loc"])) or e["msg"] for e in exc.errors()[:3])
        raise HTTPException(422, f"Invalid input: {fields}") from exc
    if "reports.generate" not in ctx.permissions and kind == "report":
        raise HTTPException(403, "Not permitted")
    if any(t == "analytics" for t, _ in _parts(kind, parsed)):
        if "analytics.query" not in ctx.permissions:
            raise HTTPException(403, "Not permitted")
    await _require_readable(db, ctx, document_ids(kind, parsed))
    run = WorkflowRun(
        tenant_id=ctx.tenant_id, user_id=ctx.user_id, type=kind, input=parsed, steps=[]
    )
    db.add(run)
    await db.flush()
    db.add(
        OutboxEvent(
            tenant_id=ctx.tenant_id,
            aggregate_type="workflow_run",
            aggregate_id=run.id,
            event_type="workflow.run",
            payload={"run_id": str(run.id), **reliability.trace_payload()},
        )
    )
    _audit(db, ctx, client, "workflow.start", run.id, {"type": kind})
    await db.refresh(run)
    return run


def _audit(
    db: AsyncSession,
    ctx: RequestContext,
    client: Client,
    action: str,
    run_id: UUID,
    meta: dict[str, Any] | None = None,
) -> None:
    audit.record(
        db,
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        client=client,
        action=action,
        resource_type="workflow_run",
        resource_id=run_id,
        meta=meta,
    )


async def own_run(db: AsyncSession, ctx: RequestContext, run_id: UUID) -> WorkflowRun:
    found = await db.scalar(
        select(WorkflowRun).where(WorkflowRun.id == run_id, WorkflowRun.user_id == ctx.user_id)
    )
    if found is None:
        raise HTTPException(404, "Workflow not found")
    return found


# --- execution -----------------------------------------------------------------------


async def _passages(db: AsyncSession, ctx: RequestContext, ids: list[str]) -> list[list[Any]]:
    wanted = [UUID(i) for i in ids]
    await _require_readable(db, ctx, wanted)
    result = []
    for document_id in wanted:
        rows = (
            await db.execute(
                select(Document.title, Chunk.section_path, Chunk.page_start, Chunk.content)
                .join(Document, Document.current_version_id == Chunk.document_version_id)
                .where(Document.id == document_id, Document.deleted_at.is_(None))
                .order_by(Chunk.ordinal)
                .limit(MAX_PASSAGES)
            )
        ).all()
        if not rows:
            raise HTTPException(409, "A document has no published content")
        result.append(
            [
                core.Passage(
                    str(document_id), title, section[-1] if section else title, page, content
                )
                for title, section, page, content in rows
            ]
        )
    return result


async def _section(
    db: AsyncSession, ctx: RequestContext, kind: str, data: dict[str, Any]
) -> dict[str, Any]:
    if kind == "analytics":
        figures = await analytics.run(db, ctx, analytics.AnalyticsQuery.model_validate(data))
        return {"type": kind, **figures}
    found = await _passages(db, ctx, data["document_ids"])
    titles = [passages[0].title for passages in found]
    if kind == "compare":
        return {"type": kind, "titles": titles, "differences": core.compare(*found)}
    if kind == "summarize":
        return {
            "type": kind,
            "documents": [
                {"title": t, "points": core.summarize(p)}
                for t, p in zip(titles, found, strict=True)
            ],
        }
    return {"type": kind, "titles": titles, "contradictions": core.contradictions(found)}


async def execute(res: Resources, tenant_id: UUID, run_id: UUID) -> None:
    """Safe to call twice: a finished or cancelled run is left alone."""
    async with tenant_session(res.sessions, tenant_id) as db:
        run = await db.scalar(select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update())
        if run is None or run.status not in ("pending", "running"):
            return
        run.status = "running"
        user = await db.get(User, run.user_id)
        if user is None or user.status != "active" or user.deleted_at is not None:
            run.status, run.error, run.finished_at = "failed", "The user is gone", sessions.now()
            return
        ctx = await sessions.context_for(
            db, user, request_id=str(run.id), session_id=uuid.uuid4(), mfa_state="ok"
        )
    try:
        sections, steps = [], []
        for number, (kind, data) in enumerate(_parts(run.type, run.input), start=1):
            async with tenant_session(res.sessions, tenant_id, ctx.user_id) as db:
                status = await db.scalar(select(WorkflowRun.status).where(WorkflowRun.id == run_id))
                if status != "running":
                    return
                sections.append(await _section(db, ctx, kind, data))
            steps.append({"step": number, "type": kind, "status": "done"})
        await _finish(res, ctx, run_id, steps, sections)
    except HTTPException as exc:
        await _fail(res, tenant_id, run_id, str(exc.detail))
    except Exception:
        log.exception("workflow_failed", run_id=str(run_id))
        await _fail(res, tenant_id, run_id, "The workflow failed")


async def _finish(
    res: Resources,
    ctx: RequestContext,
    run_id: UUID,
    steps: list[dict[str, Any]],
    sections: list[dict[str, Any]],
) -> None:
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        run = await db.scalar(select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update())
        if run is None or run.status != "running":
            return
        run.steps = steps
        run.result = {
            "title": run.input.get("title") or run.type.replace("_", " ").title(),
            "generated_on": date.today().isoformat(),
            "sections": sections,
        }
        if run.input.get("distribution") == "external":
            run.status = "waiting_approval"
            db.add(
                Approval(
                    tenant_id=ctx.tenant_id,
                    run_id=run.id,
                    reason="A report marked for distribution outside the company",
                )
            )
        else:
            run.status, run.finished_at = "succeeded", sessions.now()


async def _fail(res: Resources, tenant_id: UUID, run_id: UUID, error: str) -> None:
    async with tenant_session(res.sessions, tenant_id) as db:
        run = await db.scalar(select(WorkflowRun).where(WorkflowRun.id == run_id).with_for_update())
        if run is not None and run.status == "running":
            run.status, run.error, run.finished_at = "failed", error, sessions.now()


async def cancel(db: AsyncSession, ctx: RequestContext, client: Client, run_id: UUID) -> None:
    run = await own_run(db, ctx, run_id)
    if run.status not in CANCELLABLE:
        raise HTTPException(409, "This workflow has already finished")
    run.status, run.finished_at = "cancelled", sessions.now()
    _audit(db, ctx, client, "workflow.cancel", run.id)


async def decide(
    db: AsyncSession,
    ctx: RequestContext,
    client: Client,
    approval_id: UUID,
    approve: bool,
    comment: str | None,
) -> None:
    approval = await db.scalar(select(Approval).where(Approval.id == approval_id).with_for_update())
    if approval is None:
        raise HTTPException(404, "Approval not found")
    run = await db.scalar(select(WorkflowRun).where(WorkflowRun.id == approval.run_id))
    assert run is not None  # noqa: S101  (foreign key)
    if run.user_id == ctx.user_id:
        raise HTTPException(403, "Someone else has to approve your own request")
    if approval.status != "pending" or run.status != "waiting_approval":
        raise HTTPException(409, "This request is no longer waiting")
    approval.status = "approved" if approve else "rejected"
    approval.decided_by, approval.decided_at = ctx.user_id, sessions.now()
    approval.comment = comment
    run.status = "succeeded" if approve else "cancelled"
    run.finished_at = sessions.now()
    _audit(db, ctx, client, f"approval.{approval.status}", run.id)


# --- export --------------------------------------------------------------------------


def _tables(result: dict[str, Any]) -> list[tuple[str, list[str], list[list[str]]]]:
    """Each section as (heading, column names, rows), shared by every export format."""
    tables = []
    for section in result["sections"]:
        kind = section["type"]
        if kind == "compare":
            tables.append(
                (
                    "Comparison: " + " and ".join(section["titles"]),
                    ["Section", "Change", "Before", "After"],
                    [
                        [d["section"], d["change"], d["old"], d["new"]]
                        for d in section["differences"]
                    ],
                )
            )
        elif kind == "summarize":
            tables.append(
                (
                    "Summary",
                    ["Document", "Section", "Point"],
                    [
                        [d["title"], p["section"], p["text"]]
                        for d in section["documents"]
                        for p in d["points"]
                    ],
                )
            )
        elif kind == "analytics":
            tables.append(
                (
                    f"{section['dataset'].title()} by {section['group_by']}",
                    [section["group_by"].title(), "Total", "Records"],
                    [[r["label"], f"{r['total']:.2f}", str(r["records"])] for r in section["rows"]],
                )
            )
        else:
            tables.append(
                (
                    "Possible contradictions",
                    ["Document", "Statement", "Other document", "Other statement"],
                    [
                        [
                            c["first_source"]["title"],
                            c["first"],
                            c["second_source"]["title"],
                            c["second"],
                        ]  # fmt: skip
                        for c in section["contradictions"]
                    ],
                )
            )
    return tables


def _sources(result: dict[str, Any]) -> list[str]:
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if "document_id" in value and "title" in value:
                line = f"{value['title']}, page {value['page']}"
                if line not in found:
                    found.append(line)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(result)
    return found


def _cell(value: str) -> str:
    # A spreadsheet must not treat document text as a formula.
    return f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _line(value: str) -> str:
    # Markdown structure is line-based: a newline in document text must not end a row.
    return " ".join(value.split())


def render(result: dict[str, Any], kind: str) -> bytes:
    buffer = io.BytesIO()
    if kind == "docx":
        document = docx.Document()
        document.add_heading(result["title"], level=0)
        document.add_paragraph(f"Generated on {result['generated_on']}.")
        for heading, columns, rows in _tables(result):
            document.add_heading(heading, level=1)
            if not rows:
                document.add_paragraph("Nothing found.")
                continue
            table = document.add_table(rows=1, cols=len(columns))
            table.style = "Light Grid Accent 1"
            for cell, name in zip(table.rows[0].cells, columns, strict=True):
                cell.text = name
            for row in rows:
                for cell, value in zip(table.add_row().cells, row, strict=True):
                    cell.text = value
        document.add_heading("Sources", level=1)
        for source in _sources(result):
            document.add_paragraph(source, style="List Bullet")
        document.save(buffer)
    elif kind == "xlsx":
        book = openpyxl.Workbook()
        assert book.active is not None  # noqa: S101
        book.remove(book.active)
        for number, (heading, columns, rows) in enumerate(_tables(result), start=1):
            sheet = book.create_sheet(f"Section {number}")
            sheet.append([_cell(heading)])
            sheet.append(columns)
            for row in rows:
                sheet.append([_cell(v) for v in row])
        sources = book.create_sheet("Sources")
        for source in _sources(result):
            sources.append([_cell(source)])
        book.save(buffer)
    else:
        lines = [f"# {_line(result['title'])}", "", f"Generated on {result['generated_on']}."]
        for heading, columns, rows in _tables(result):
            lines += ["", f"## {_line(heading)}", "", "| " + " | ".join(columns) + " |"]
            lines.append("|---" * len(columns) + "|")
            lines += [
                "| " + " | ".join(_line(v).replace("|", "\\|") for v in row) + " |" for row in rows
            ]
        lines += ["", "## Sources", ""] + [f"- {s}" for s in _sources(result)]
        buffer.write("\n".join(lines).encode())
    return buffer.getvalue()


async def export(
    db: AsyncSession, ctx: RequestContext, client: Client, run_id: UUID, kind: str
) -> bytes:
    run = await own_run(db, ctx, run_id)
    if run.status == "waiting_approval":
        raise HTTPException(409, "This report is waiting for approval")
    if run.status != "succeeded" or run.result is None:
        raise HTTPException(409, "There is nothing to export")
    # Access may have been removed since the run.
    await _require_readable(db, ctx, document_ids(run.type, run.input))
    _audit(db, ctx, client, "report.export", run.id, {"format": kind})
    return render(run.result, kind)
