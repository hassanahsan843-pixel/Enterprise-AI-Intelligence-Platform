"""Admin routes."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid6 import uuid7

from app.api.deps import current, resources, transaction
from app.api.v1.common import Cursor, Limit, todo
from app.models.platform import ModelProvider, ModelRegistry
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
from app.services import audit, metrics, models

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


@router.get("/admin/prompts")
async def list_prompts(cursor: Cursor = None, limit: Limit = 50) -> Page[PromptOut]:
    todo()


@router.post("/admin/prompts", status_code=201)
async def create_prompt(body: PromptWrite) -> PromptOut:
    todo()


@router.get("/admin/prompts/{prompt_id}")
async def get_prompt(prompt_id: UUID) -> PromptOut:
    todo()


@router.patch("/admin/prompts/{prompt_id}")
async def update_prompt(prompt_id: UUID, body: PromptWrite) -> PromptOut:
    todo()


@router.delete("/admin/prompts/{prompt_id}", status_code=204, response_model=None)
async def delete_prompt(prompt_id: UUID) -> None:
    todo()


@router.post(
    "/admin/prompts/{prompt_id}/versions/{version}/activate", status_code=204, response_model=None
)
async def activate_prompt(prompt_id: UUID, version: int, body: PromptActivate) -> None:
    todo()


@router.get("/admin/evaluations/datasets")
async def list_datasets(cursor: Cursor = None, limit: Limit = 50) -> Page[DatasetOut]:
    todo()


@router.post("/admin/evaluations/datasets", status_code=201)
async def create_dataset(body: DatasetCreate) -> DatasetOut:
    todo()


@router.post("/admin/evaluations/run", status_code=202)
async def run_evaluation(body: EvalRunRequest) -> EvalRunOut:
    todo()


@router.get("/admin/evaluations/runs")
async def list_runs(cursor: Cursor = None, limit: Limit = 50) -> Page[EvalRunOut]:
    todo()


@router.get("/admin/evaluations/runs/{run_id}")
async def get_run(run_id: UUID) -> EvalRunOut:
    todo()


@router.get("/admin/evaluations/compare")
async def compare_runs(a: UUID, b: UUID) -> EvalComparison:
    todo()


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
