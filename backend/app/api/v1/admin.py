"""Admin routes."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from app.api.deps import current, resources, transaction
from app.api.v1.common import Cursor, Limit
from app.models.platform import (
    EvalDataset,
    EvalRun,
    ModelProvider,
    ModelRegistry,
    PromptTemplate,
    PromptVersion,
)
from app.schemas.admin import (
    DatasetCreate,
    DatasetOut,
    EvalComparison,
    EvalRunOut,
    EvalRunRequest,
    MetricsOut,
    ModelOut,
    ModelWrite,
    PromptActivate,
    PromptOut,
    PromptWrite,
    ProviderOut,
)
from app.schemas.common import Page
from app.services import audit, evaluations, metrics, models

router = APIRouter()


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise HTTPException(422, "Invalid cursor") from exc


def _model(row: ModelRegistry, provider: str) -> ModelOut:
    return ModelOut(
        id=row.id,
        created_at=row.created_at,
        purpose=row.purpose,  # type: ignore[arg-type]
        provider=provider,
        params=row.params,
        dim=row.dim,
        cost_input_per_1k=float(row.cost_input_per_1k),
        cost_output_per_1k=float(row.cost_output_per_1k),
        platform=row.tenant_id is None,
        model_name=row.model_name,
        version=row.version,
        data_policy=row.data_policy,
        status=row.status,
        is_default=row.is_default,
    )


async def _find_model(db: AsyncSession, model_id: UUID) -> tuple[ModelRegistry, str]:
    row = (
        await db.execute(
            select(ModelRegistry, ModelProvider.name)
            .join(ModelProvider, ModelProvider.id == ModelRegistry.provider_id)
            .where(ModelRegistry.id == model_id)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Model not found")
    return row[0], row[1]


async def _write_model(
    db: AsyncSession, request: Request, row: ModelRegistry, body: ModelWrite
) -> ModelOut:
    # The embedding model decides how everything is indexed; changing it needs a rebuild.
    if body.purpose == "embedding" or row.purpose == "embedding":
        raise HTTPException(422, "Embedding models cannot be changed here")
    provider = await db.get(ModelProvider, body.provider_id)
    if provider is None:
        raise HTTPException(422, "Unknown provider")
    if body.is_default:
        await db.execute(
            update(ModelRegistry)
            .where(
                ModelRegistry.tenant_id == current(request).tenant_id,
                ModelRegistry.purpose == body.purpose,
                ModelRegistry.id != row.id,
            )
            .values(is_default=False)
        )
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "This model already exists") from exc
    await db.refresh(row)
    ctx = current(request)
    audit.record(
        db,
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        client=audit.client_of(request),
        action="model.write",
        resource_type="model",
        resource_id=row.id,
        meta={"model": row.model_name, "provider": provider.name, "status": row.status},
    )
    return _model(row, provider.name)


@router.get("/admin/models/providers")
async def list_providers(request: Request) -> list[ProviderOut]:
    settings = resources(request).settings
    async with transaction(request) as db:
        rows = await db.scalars(select(ModelProvider).order_by(ModelProvider.name))
        return [
            ProviderOut(id=p.id, name=p.name, configured=models.available(settings, p.name))
            for p in rows
        ]


@router.get("/admin/models")
async def list_models(request: Request, cursor: Cursor = None, limit: Limit = 50) -> Page[ModelOut]:
    query = select(ModelRegistry, ModelProvider.name).join(
        ModelProvider, ModelProvider.id == ModelRegistry.provider_id
    )
    if cursor:
        query = query.where(ModelRegistry.id > _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.execute(query.order_by(ModelRegistry.id).limit(limit + 1))).all()
        items = [_model(r[0], r[1]) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/admin/models", status_code=201)
async def create_model(body: ModelWrite, request: Request) -> ModelOut:
    """A model for your own organisation. Platform models cannot be edited."""
    async with transaction(request) as db:
        row = ModelRegistry(id=uuid7(), tenant_id=current(request).tenant_id, purpose=body.purpose)
        return await _write_model(db, request, row, body)


@router.get("/admin/models/{model_id}")
async def get_model(model_id: UUID, request: Request) -> ModelOut:
    async with transaction(request) as db:
        return _model(*await _find_model(db, model_id))


@router.patch("/admin/models/{model_id}")
async def update_model(model_id: UUID, body: ModelWrite, request: Request) -> ModelOut:
    async with transaction(request) as db:
        row, _ = await _find_model(db, model_id)
        if row.tenant_id is None:
            raise HTTPException(403, "Platform models cannot be edited")
        return await _write_model(db, request, row, body)


@router.delete("/admin/models/{model_id}", status_code=204, response_model=None)
async def delete_model(model_id: UUID, request: Request) -> None:
    """Retire a model. The row stays, because past answers refer to it."""
    async with transaction(request) as db:
        row, _ = await _find_model(db, model_id)
        if row.tenant_id is None:
            raise HTTPException(403, "Platform models cannot be edited")
        row.status, row.is_default = "deprecated", False


# --- prompts -------------------------------------------------------------------------
# A prompt's text is versioned and never edited in place: a change is a new draft version,
# and a version goes live only with a passing evaluation run behind it.


async def _prompt_out(db: AsyncSession, row: PromptTemplate) -> PromptOut:
    active = await db.scalar(
        select(PromptVersion.version).where(
            PromptVersion.template_id == row.id, PromptVersion.status == "active"
        )
    )
    return PromptOut(
        id=row.id,
        created_at=row.created_at,
        key=row.key,
        description=row.description,
        active_version=active,
    )


async def _prompt(
    db: AsyncSession, request: Request, prompt_id: UUID, edit: bool
) -> PromptTemplate:
    row = await db.scalar(select(PromptTemplate).where(PromptTemplate.id == prompt_id))
    if row is None:
        raise HTTPException(404, "Prompt not found")
    if edit and row.tenant_id != current(request).tenant_id:
        raise HTTPException(
            403, "Platform prompts cannot be edited; create your own with the same key"
        )
    return row


async def _add_version(
    db: AsyncSession, request: Request, template: PromptTemplate, body: PromptWrite
) -> None:
    latest = await db.scalar(
        select(func.max(PromptVersion.version)).where(PromptVersion.template_id == template.id)
    )
    db.add(
        PromptVersion(
            tenant_id=template.tenant_id,
            template_id=template.id,
            version=(latest or 0) + 1,
            body=body.body,
            variables_schema=body.variables_schema,
            created_by=current(request).user_id,
        )
    )


@router.get("/admin/prompts")
async def list_prompts(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[PromptOut]:
    """This tenant's prompts and the platform's, which a tenant prompt with the same key
    replaces."""
    query = select(PromptTemplate)
    if cursor:
        query = query.where(PromptTemplate.id > _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(PromptTemplate.id).limit(limit + 1))).all()
        items = [await _prompt_out(db, r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/admin/prompts", status_code=201)
async def create_prompt(body: PromptWrite, request: Request) -> PromptOut:
    ctx = current(request)
    try:
        async with transaction(request) as db:
            template = PromptTemplate(
                tenant_id=ctx.tenant_id, key=body.key, description=body.description
            )
            db.add(template)
            await db.flush()
            await _add_version(db, request, template, body)
            audit.record(
                db,
                tenant_id=ctx.tenant_id,
                actor_user_id=ctx.user_id,
                client=audit.client_of(request),
                action="prompt.create",
                resource_type="prompt",
                resource_id=template.id,
                meta={"key": body.key},
            )
            await db.flush()
            await db.refresh(template)
            return await _prompt_out(db, template)
    except IntegrityError as exc:
        raise HTTPException(409, "This tenant already has a prompt with that key") from exc


@router.get("/admin/prompts/{prompt_id}")
async def get_prompt(prompt_id: UUID, request: Request) -> PromptOut:
    async with transaction(request) as db:
        return await _prompt_out(db, await _prompt(db, request, prompt_id, edit=False))


@router.get("/admin/prompts/{prompt_id}/versions")
async def list_prompt_versions(prompt_id: UUID, request: Request) -> list[dict[str, Any]]:
    async with transaction(request) as db:
        await _prompt(db, request, prompt_id, edit=False)
        rows = await db.scalars(
            select(PromptVersion)
            .where(PromptVersion.template_id == prompt_id)
            .order_by(PromptVersion.version.desc())
        )
        return [
            {
                "version": r.version,
                "status": r.status,
                "body": r.body,
                "eval_run_id": str(r.eval_run_id) if r.eval_run_id else None,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]


@router.patch("/admin/prompts/{prompt_id}")
async def update_prompt(prompt_id: UUID, body: PromptWrite, request: Request) -> PromptOut:
    """A new draft version; the active one keeps answering until another is activated."""
    ctx = current(request)
    async with transaction(request) as db:
        template = await _prompt(db, request, prompt_id, edit=True)
        if body.key != template.key:
            raise HTTPException(422, "A prompt's key cannot change")
        template.description = body.description
        await _add_version(db, request, template, body)
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="prompt.update",
            resource_type="prompt",
            resource_id=template.id,
        )
        await db.flush()
        return await _prompt_out(db, template)


@router.delete("/admin/prompts/{prompt_id}", status_code=204, response_model=None)
async def delete_prompt(prompt_id: UUID, request: Request) -> None:
    """Retires every version. Rows stay, because past answers name the version they used."""
    ctx = current(request)
    async with transaction(request) as db:
        template = await _prompt(db, request, prompt_id, edit=True)
        await db.execute(
            update(PromptVersion)
            .where(PromptVersion.template_id == template.id)
            .values(status="retired")
        )
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="prompt.delete",
            resource_type="prompt",
            resource_id=template.id,
        )


@router.post(
    "/admin/prompts/{prompt_id}/versions/{version}/activate", status_code=204, response_model=None
)
async def activate_prompt(
    prompt_id: UUID, version: int, body: PromptActivate, request: Request
) -> None:
    ctx = current(request)
    async with transaction(request) as db:
        template = await _prompt(db, request, prompt_id, edit=True)
        chosen = await db.scalar(
            select(PromptVersion).where(
                PromptVersion.template_id == template.id, PromptVersion.version == version
            )
        )
        if chosen is None:
            raise HTTPException(404, "Prompt version not found")
        run = await evaluations.own_run(db, ctx, body.eval_run_id)
        if run.status != "succeeded" or not run.gate_passed:
            raise HTTPException(409, "Activation needs a finished evaluation run that passed")
        await db.execute(
            update(PromptVersion)
            .where(PromptVersion.template_id == template.id, PromptVersion.status == "active")
            .values(status="retired")
        )
        chosen.status, chosen.eval_run_id = "active", run.id
        audit.record(
            db,
            tenant_id=ctx.tenant_id,
            actor_user_id=ctx.user_id,
            client=audit.client_of(request),
            action="prompt.activate",
            resource_type="prompt",
            resource_id=template.id,
            meta={"version": version, "eval_run_id": str(run.id)},
        )


# --- evaluations ---------------------------------------------------------------------


@router.get("/admin/evaluations/datasets")
async def list_datasets(
    request: Request, cursor: Cursor = None, limit: Limit = 50
) -> Page[DatasetOut]:
    query = select(EvalDataset).where(EvalDataset.tenant_id == current(request).tenant_id)
    if cursor:
        query = query.where(EvalDataset.id > _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(EvalDataset.id).limit(limit + 1))).all()
        items = [DatasetOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.post("/admin/evaluations/datasets", status_code=201)
async def create_dataset(body: DatasetCreate, request: Request) -> DatasetOut:
    cases = [c.model_dump() for c in body.cases]
    try:
        async with transaction(request) as db:
            dataset = await evaluations.create_dataset(
                db, current(request), body.name, body.version, cases
            )
            await db.flush()
            await db.refresh(dataset)
            return DatasetOut.model_validate(dataset)
    except IntegrityError as exc:
        raise HTTPException(409, "That dataset name and version already exist") from exc


@router.post("/admin/evaluations/run", status_code=202)
async def run_evaluation(body: EvalRunRequest, request: Request) -> EvalRunOut:
    if body.suite not in evaluations.SUITES:
        raise HTTPException(
            422, "Generation and security suites run offline from evaluation/ in CI"
        )
    ctx = current(request)
    async with transaction(request) as db:
        await evaluations.own_dataset(db, ctx, body.dataset_id)
        run = EvalRun(
            tenant_id=ctx.tenant_id,
            dataset_id=body.dataset_id,
            config=body.config | {"suite": body.suite},
        )
        db.add(run)
        await db.flush()
        await db.refresh(run)
        out = EvalRunOut.model_validate(run)
    evaluations.start(resources(request), ctx, run.id)
    return out


@router.get("/admin/evaluations/runs")
async def list_runs(request: Request, cursor: Cursor = None, limit: Limit = 50) -> Page[EvalRunOut]:
    """Newest first."""
    query = select(EvalRun).where(EvalRun.tenant_id == current(request).tenant_id)
    if cursor:
        query = query.where(EvalRun.id < _uuid(cursor))
    async with transaction(request) as db:
        rows = (await db.scalars(query.order_by(EvalRun.id.desc()).limit(limit + 1))).all()
        items = [EvalRunOut.model_validate(r) for r in rows[:limit]]
    return Page(items=items, next_cursor=str(items[-1].id) if len(rows) > limit else None)


@router.get("/admin/evaluations/runs/{run_id}")
async def get_run(run_id: UUID, request: Request) -> EvalRunOut:
    async with transaction(request) as db:
        return EvalRunOut.model_validate(await evaluations.own_run(db, current(request), run_id))


@router.get("/admin/evaluations/compare")
async def compare_runs(a: UUID, b: UUID, request: Request) -> EvalComparison:
    ctx = current(request)
    async with transaction(request) as db:
        first, second = await evaluations.own_run(db, ctx, a), await evaluations.own_run(db, ctx, b)
        return EvalComparison(a=a, b=b, deltas=evaluations.compare(first.summary, second.summary))


@router.get("/admin/metrics/overview")
async def metrics_overview(request: Request) -> MetricsOut:
    async with transaction(request) as db:
        return MetricsOut(values=await metrics.overview(db))


@router.get("/admin/metrics/cost")
async def metrics_cost(request: Request) -> MetricsOut:
    async with transaction(request) as db:
        return MetricsOut(values=await metrics.cost(db))


@router.get("/admin/metrics/quality")
async def metrics_quality(request: Request) -> MetricsOut:
    async with transaction(request) as db:
        return MetricsOut(values=await metrics.quality(db))
