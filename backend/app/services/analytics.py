"""Business figures through fixed query templates.

There is deliberately no free-form or model-written SQL: a caller chooses a dataset, a
grouping and a date range, and nothing else can reach the database.
"""

from datetime import date
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestContext
from app.models.identity import Department
from app.models.workflows import BusinessRecord

# Only these roles see every department; everyone else sees their own and company-wide rows.
SEE_ALL = frozenset({"tenant_admin", "platform_admin"})


class AnalyticsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: Literal["sales", "expenses", "headcount"]
    group_by: Literal["month", "department"] = "month"
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def range_is_in_order(self) -> "AnalyticsQuery":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        return self


async def run(db: AsyncSession, ctx: RequestContext, query: AnalyticsQuery) -> dict[str, object]:
    if "analytics.query" not in ctx.permissions:
        raise HTTPException(403, "Not permitted")
    month = func.to_char(BusinessRecord.period, "YYYY-MM")
    label = month if query.group_by == "month" else func.coalesce(Department.name, "Company-wide")
    statement = (
        select(label.label("label"), func.sum(BusinessRecord.value), func.count())
        .select_from(BusinessRecord)
        .outerjoin(Department, Department.id == BusinessRecord.department_id)
        .where(BusinessRecord.dataset == query.dataset)
        .group_by(label)
        .order_by(label)
        .limit(1000)
    )
    if query.date_from:
        statement = statement.where(BusinessRecord.period >= query.date_from)
    if query.date_to:
        statement = statement.where(BusinessRecord.period <= query.date_to)
    restricted = not (ctx.roles & SEE_ALL)
    if restricted:
        statement = statement.where(
            or_(
                BusinessRecord.department_id.is_(None),
                BusinessRecord.department_id == ctx.department_id,
            )
        )
    rows = [
        {"label": name, "total": float(total), "records": count}
        for name, total, count in await db.execute(statement)
    ]
    return {
        "dataset": query.dataset,
        "group_by": query.group_by,
        "restricted_to_own_department": restricted,
        "rows": rows,
    }
