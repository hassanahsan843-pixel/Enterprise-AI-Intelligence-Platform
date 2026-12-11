from fastapi import APIRouter, Depends

from app.api.deps import authorize
from app.api.v1 import admin, audit_logs, auth, chat, documents, organization, uploads, workflows
from app.schemas.common import Problem

_PROBLEM = {
    "model": Problem,
    "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
}

router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(authorize)],
    responses={status: _PROBLEM for status in (401, 403, 422, 429, 501)},
)
for module, tag in (
    (auth, "auth"),
    (organization, "organization"),
    (documents, "documents"),
    (uploads, "documents"),
    (chat, "chat"),
    (admin, "admin"),
    (workflows, "workflows"),
    (audit_logs, "audit"),
):
    router.include_router(module.router, tags=[tag])
