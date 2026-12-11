"""Multipart upload routes."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Header, HTTPException, Request, UploadFile
from pydantic import ValidationError

from app.api.deps import current, resources
from app.schemas.documents import AclEntry, DocumentAccepted
from app.services import audit, documents

router = APIRouter()

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)]


def _acl(entries: list[str]) -> list[AclEntry]:
    result = []
    for entry in entries:
        kind, _, rest = entry.partition(":")
        identifier, _, permission = rest.partition(":")
        try:
            result.append(
                AclEntry.model_validate(
                    {
                        "principal_type": kind,
                        "principal_id": identifier or None,
                        "permission": permission or "read",
                    }
                )
            )
        except ValidationError as exc:
            raise HTTPException(422, "Invalid access list entry") from exc
    return result


@router.post("/documents", status_code=202)
async def upload_document(
    request: Request,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=200)],
    classification: Annotated[int, Form(ge=0, le=3)] = 1,
    department_id: Annotated[UUID | None, Form()] = None,
    document_type: Annotated[str | None, Form(max_length=100)] = None,
    acl: Annotated[list[str] | None, Form(description="principal_type:uuid[:permission]")] = None,
    tags: Annotated[list[str] | None, Form()] = None,
    effective_date: Annotated[date | None, Form()] = None,
    expiry_date: Annotated[date | None, Form()] = None,
    idempotency_key: IdempotencyKey = None,
) -> DocumentAccepted:
    new = documents.NewDocument(
        title=title,
        classification=classification,
        department_id=department_id,
        document_type=document_type or None,
        acl=_acl(acl or []),
        tags=tags or [],
        effective_date=effective_date,
        expiry_date=expiry_date,
    )
    return await documents.accept(
        resources(request),
        current(request),
        audit.client_of(request),
        file,
        new,
        idempotency_key=idempotency_key,
    )


@router.post("/documents/{document_id}/versions", status_code=202)
async def upload_version(
    request: Request,
    document_id: UUID,
    file: Annotated[UploadFile, File()],
    idempotency_key: IdempotencyKey = None,
) -> DocumentAccepted:
    return await documents.accept(
        resources(request),
        current(request),
        audit.client_of(request),
        file,
        None,
        document_id,
        idempotency_key,
    )
