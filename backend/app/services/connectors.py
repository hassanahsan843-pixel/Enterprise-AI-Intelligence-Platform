"""Incremental sync from a folder on the server or an S3-compatible bucket.

Each sync lists the source, hashes every supported file and compares it with what the last
sync saw (kept in the connector's cursor): a new file becomes a new document, a changed file
a new version of its document, and an unchanged one is skipped. A file that disappeared is
deleted only when the connector says so ("delete_missing"), because a moved or renamed
folder must not wipe the library.

The sources a tenant may name are fenced by the platform's settings and by the tenant: folders
must sit under EAP_CONNECTOR_ROOT/<tenant id>/ and objects under <tenant id>/ in a bucket listed
in EAP_CONNECTOR_BUCKETS, so one tenant can never read the platform's own buckets or another
tenant's files, even when an installation shares one root or bucket between them.

Cloud kinds (SharePoint, Google Drive, OneDrive, APIs, databases) can be configured but need
credentials and network access to their services, which this deployment does not have; their
sync is refused.
"""

import hashlib
import io
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog
from fastapi import HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import Settings
from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.ingestion import formats
from app.ingestion.errors import Rejected
from app.models.documents import ConnectorConfig, ConnectorSyncRun, Document
from app.schemas.documents import AclEntry
from app.services import documents, sessions
from app.services.audit import Client

log = structlog.get_logger()
LOCAL_KINDS = {"folder", "s3"}
MAX_FILES = 5000


class Common(BaseModel):
    model_config = ConfigDict(extra="forbid")
    classification: int = Field(1, ge=0, le=3)
    acl: list[str] = ["tenant"]  # principal_type[:uuid], as for uploads
    document_type: str | None = Field(None, max_length=100)
    delete_missing: bool = False


class FolderConfig(Common):
    path: str = Field(min_length=1, max_length=500)


class S3Config(Common):
    bucket: str = Field(min_length=3, max_length=63)
    prefix: str = Field("", max_length=500)

    @field_validator("prefix")
    @classmethod
    def _inside(cls, value: str) -> str:
        # Some S3 servers store keys as file paths and resolve "..": never let one climb out of
        # the organization's folder.
        if ".." in value.replace("\\", "/").split("/") or "\x00" in value:
            raise ValueError("the prefix may not contain '..'")
        return value


def check_config(
    settings: Settings, tenant_id: uuid.UUID, kind: str, config: dict[str, Any]
) -> dict[str, Any]:
    """Validate a connector's settings and its fence. Cloud kinds keep what was given."""
    if kind not in LOCAL_KINDS:
        return config
    try:
        parsed: Common = (FolderConfig if kind == "folder" else S3Config).model_validate(config)
    except ValidationError as exc:
        raise HTTPException(422, f"Invalid connector config: {exc.errors()[0]['msg']}") from exc
    if isinstance(parsed, FolderConfig):
        _folder(settings, tenant_id, parsed.path)
    elif isinstance(parsed, S3Config) and parsed.bucket not in settings.connector_buckets:
        raise HTTPException(422, "That bucket is not open to connectors (EAP_CONNECTOR_BUCKETS)")
    _acl(parsed.acl)
    return parsed.model_dump()


def _folder(settings: Settings, tenant_id: uuid.UUID, relative: str) -> Path:
    if not settings.connector_root:
        raise HTTPException(422, "Folder connectors are off (EAP_CONNECTOR_ROOT is not set)")
    root = (Path(settings.connector_root) / str(tenant_id)).resolve()
    target = (root / relative).resolve()
    # resolve() follows links, so a link pointing outside the root is caught here too.
    if not target.is_relative_to(root) or not target.is_dir():
        raise HTTPException(
            422, "The folder must be an existing folder under this organization's connector root"
        )
    return target


def _prefix(tenant_id: uuid.UUID, prefix: str) -> str:
    """Where a tenant's objects live in a shared bucket."""
    return f"{tenant_id}/{prefix.lstrip('/')}"


def _acl(entries: list[str]) -> list[AclEntry]:
    result = []
    for entry in entries:
        kind, _, identifier = entry.partition(":")
        try:
            ident = uuid.UUID(identifier) if identifier else None
            result.append(AclEntry.model_validate({"principal_type": kind, "principal_id": ident}))
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, f"Invalid ACL entry: {entry}") from exc
    return result


@dataclass
class Item:
    name: str  # path inside the source, the sync's key
    data: bytes


async def _list(
    res: Resources, tenant_id: uuid.UUID, kind: str, config: dict[str, Any]
) -> AsyncIterator[Item]:
    count = 0
    if kind == "folder":
        root = _folder(res.settings, tenant_id, config["path"])
        for path in sorted(root.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue  # links could lead out of the fence
            count += 1
            if count > MAX_FILES:
                raise HTTPException(422, f"More than {MAX_FILES} files; narrow the folder")
            if path.stat().st_size <= res.settings.max_upload_bytes and _supported(path.name):
                yield Item(path.relative_to(root).as_posix(), path.read_bytes())
        return
    async with res.s3() as client:
        paginator = client.get_paginator("list_objects_v2")
        prefix = _prefix(tenant_id, config["prefix"])
        async for page in paginator.paginate(Bucket=config["bucket"], Prefix=prefix):
            for entry in page.get("Contents", []):
                count += 1
                if count > MAX_FILES:
                    raise HTTPException(422, f"More than {MAX_FILES} objects; narrow the prefix")
                key = entry["Key"]
                if entry["Size"] > res.settings.max_upload_bytes or not _supported(key):
                    continue
                body = await client.get_object(Bucket=config["bucket"], Key=key)
                yield Item(key, await body["Body"].read())


def _supported(name: str) -> bool:
    try:
        formats.kind_of(name)
    except Rejected:
        return False
    return True


async def sync(
    res: Resources, ctx: RequestContext, client: Client, connector_id: uuid.UUID
) -> dict[str, int]:
    def session() -> Any:
        return tenant_session(res.sessions, ctx.tenant_id, ctx.user_id)

    async with session() as db:
        connector = await db.get(ConnectorConfig, connector_id)
        if connector is None:
            raise HTTPException(404, "Connector not found")
        if connector.kind not in LOCAL_KINDS:
            raise HTTPException(
                422, f"{connector.kind} needs credentials and network access this deployment lacks"
            )
        if not connector.enabled:
            raise HTTPException(409, "The connector is disabled")
        config = check_config(res.settings, ctx.tenant_id, connector.kind, connector.config)
        seen: dict[str, dict[str, str]] = json.loads(connector.cursor or "{}")
        run = ConnectorSyncRun(tenant_id=ctx.tenant_id, connector_id=connector.id, status="running")
        db.add(run)
        await db.flush()
        run_id = run.id
    stats = {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0, "failed": 0}
    now: dict[str, dict[str, str]] = {}
    status = "failed"
    try:
        async for item in _list(res, ctx.tenant_id, connector.kind, config):
            digest = hashlib.sha256(item.data).hexdigest()
            before = seen.get(item.name)
            if before and before["sha256"] == digest:
                now[item.name] = before
                stats["unchanged"] += 1
                continue
            upload = UploadFile(io.BytesIO(item.data), filename=Path(item.name).name)
            new = None
            if before is None:
                new = documents.NewDocument(
                    title=Path(item.name).stem[:200] or "Untitled",
                    classification=config["classification"],
                    document_type=config["document_type"],
                    acl=_acl(config["acl"]),
                )
            try:
                accepted = await documents.accept(
                    res,
                    ctx,
                    client,
                    upload,
                    new,
                    uuid.UUID(before["document_id"]) if before else None,
                )
            except HTTPException as exc:
                log.warning(
                    "connector_item_failed", connector=str(connector_id), status=exc.status_code
                )
                stats["failed"] += 1
                if before:
                    now[item.name] = before
                continue
            now[item.name] = {"sha256": digest, "document_id": str(accepted.id)}
            stats["updated" if before else "added"] += 1
        if config["delete_missing"]:
            for name in seen.keys() - now.keys():
                async with session() as db:
                    document = await db.get(Document, uuid.UUID(seen[name]["document_id"]))
                    if document is not None and document.deleted_at is None:
                        await documents.delete_document(db, ctx, document)
                        stats["deleted"] += 1
        else:
            now |= {k: v for k, v in seen.items() if k not in now}
        status = "succeeded"
    except Exception:
        log.exception("connector_sync_failed", connector=str(connector_id))
        now = seen | now
        raise
    finally:
        async with session() as db:
            stored = await db.get(ConnectorConfig, connector_id)
            run = await db.get(ConnectorSyncRun, run_id)
            if stored is not None:
                stored.cursor = json.dumps(now)
            if run is not None:
                run.status, run.stats, run.finished_at = status, stats, sessions.now()
    return stats
