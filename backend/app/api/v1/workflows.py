"""Workflows, approvals, business figures and content health."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import Field
from sqlalchemy import select

from app.api.deps import current, resources, transaction
from app.core.db import tenant_session
from app.models.workflows import Approval, BusinessRecord, WorkflowRun
from app.schemas.admin import ApprovalDecision, ApprovalOut, WorkflowCreate, WorkflowOut
from app.schemas.common import Request as Body
from app.services import audit, content_health, permissions, ratelimit, workflows

router = APIRouter()
TERMINAL = ("succeeded", "failed", "cancelled", "waiting_approval")
MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "md": "text/markdown; charset=utf-8",
}


def _out(run: WorkflowRun) -> WorkflowOut:
    return WorkflowOut.model_validate(run)


@router.post("/workflows", status_code=202)
async def create_workflow(body: WorkflowCreate, request: Request) -> WorkflowOut:
    ctx = current(request)
    res = resources(request)
    await ratelimit.hit(res.redis, "workflow", (str(ctx.tenant_id), str(ctx.user_id)), 10)
    async with transaction(request) as db:
        run = await workflows.create(db, ctx, audit.client_of(request), body.type, body.input)
        return _out(run)


@router.get("/workflows")
async def list_workflows(request: Request) -> list[WorkflowOut]:
    """Your latest 50 runs."""
    async with transaction(request) as db:
        rows = await db.scalars(
            select(WorkflowRun)
            .where(WorkflowRun.user_id == current(request).user_id)
            .order_by(WorkflowRun.id.desc())
            .limit(50)
        )
        return [_out(r) for r in rows]


@router.get("/workflows/{workflow_id}")
async def get_workflow(workflow_id: UUID, request: Request) -> WorkflowOut:
    ctx = current(request)
    async with transaction(request) as db:
        run = await workflows.own_run(db, ctx, workflow_id)
        out = _out(run)
        # A result quotes documents, so it is hidden once any of them is unreadable.
        ids = workflows.document_ids(run.type, run.input)
        readable = await permissions.filter_documents(db, ctx, ids)
        if set(ids) - readable:
            out.result, out.error = None, "You no longer have access to a source"
        return out


@router.get("/workflows/{workflow_id}/stream", response_class=StreamingResponse)
async def stream_workflow(workflow_id: UUID, request: Request) -> StreamingResponse:
    ctx, res = current(request), resources(request)
    async with transaction(request) as db:
        await workflows.own_run(db, ctx, workflow_id)

    async def events() -> AsyncIterator[str]:
        previous = ""
        for _ in range(600):
            async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
                status = (await workflows.own_run(db, ctx, workflow_id)).status
            if status != previous:
                yield f"event: status\ndata: {json.dumps({'status': status})}\n\n"
                previous = status
            if status in TERMINAL:
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/workflows/{workflow_id}/cancel", status_code=202, response_model=None)
async def cancel_workflow(workflow_id: UUID, request: Request) -> None:
    async with transaction(request) as db:
        await workflows.cancel(db, current(request), audit.client_of(request), workflow_id)


@router.get("/workflows/{workflow_id}/export", response_class=Response)
async def export_workflow(
    workflow_id: UUID, request: Request, format: Literal["docx", "xlsx", "md"] = "docx"
) -> Response:
    async with transaction(request) as db:
        data = await workflows.export(
            db, current(request), audit.client_of(request), workflow_id, format
        )
    return Response(
        data,
        media_type=MEDIA[format],
        headers={"Content-Disposition": f'attachment; filename="report.{format}"'},
    )


@router.get("/approvals")
async def list_approvals(request: Request) -> list[ApprovalOut]:
    """Requests waiting for someone else's decision. The content is not shown here."""
    async with transaction(request) as db:
        rows = await db.scalars(
            select(Approval)
            .join(WorkflowRun, WorkflowRun.id == Approval.run_id)
            .where(
                Approval.status == "pending",
                WorkflowRun.status == "waiting_approval",
                WorkflowRun.user_id != current(request).user_id,
            )
            .order_by(Approval.id)
            .limit(100)
        )
        return [ApprovalOut.model_validate(r) for r in rows]


@router.post("/approvals/{approval_id}/decision", status_code=204, response_model=None)
async def decide_approval(approval_id: UUID, body: ApprovalDecision, request: Request) -> None:
    async with transaction(request) as db:
        await workflows.decide(
            db,
            current(request),
            audit.client_of(request),
            approval_id,
            body.decision == "approve",
            body.comment,
        )


class Record(Body):
    dataset: Literal["sales", "expenses", "headcount"]
    department_id: UUID | None = None
    period: date
    value: Decimal = Field(max_digits=18, decimal_places=2)


class Records(Body):
    records: list[Record] = Field(min_length=1, max_length=5000)


@router.post("/admin/analytics/records", status_code=201, response_model=None)
async def add_records(body: Records, request: Request) -> None:
    """Load figures that analytics workflows can total."""
    ctx = current(request)
    async with transaction(request) as db:
        db.add_all(
            BusinessRecord(id=uuid.uuid4(), tenant_id=ctx.tenant_id, **r.model_dump())
            for r in body.records
        )
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="analytics.load",
            resource_type="business_records",
            meta={"records": len(body.records)},
        )


@router.get("/admin/content-health")
async def content_health_report(request: Request) -> dict[str, object]:
    """Documents that expired or expire within 30 days."""
    async with transaction(request) as db:
        return await content_health.report(db, current(request))
