"""Answering a question: retrieve, check evidence, generate, verify each sentence, persist.

Generation runs in a background task that writes events to a Redis stream, so a browser that
loses its connection can pick up where it stopped without generating again. Only sentences
that passed verification are ever sent.
"""

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import date
from string import Template
from typing import Any

import structlog
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import citations, guardrails, llm, routing
from app.ai.retrieval import engine
from app.ai.retrieval.types import Config, Filters, Result, Source
from app.core import reliability, telemetry
from app.core.context import RequestContext
from app.core.db import tenant_session
from app.core.resources import Resources
from app.models.conversations import Citation, Conversation, Message, MessageRetrieval
from app.models.documents import Chunk, Document, PiiFinding
from app.models.identity import Tenant, TenantQuota
from app.models.platform import (
    ModelRegistry,
    PromptTemplate,
    PromptVersion,
    TenantSetting,
    UsageRecord,
)
from app.schemas.chat import CitationOut, MessageOut
from app.services import audit, library, models, permissions, sessions
from app.services.audit import Client

log = structlog.get_logger()
STREAM_SECONDS = 3600
KEEP_ALIVE_MS = 15_000
STALE_SECONDS = 360
ANSWER_TOKENS = 600
RETRIEVAL = Config(final_k=6, token_budget=3500)

ABSTENTIONS = {
    "insufficient_evidence": "I couldn't find anything you have access to that answers this.",
    "not_in_sources": "The documents I found don't answer this question.",
    "unsupported_answer": "I couldn't confirm an answer from the documents, so I won't guess.",
    "no_eligible_model": "No language model is allowed to process the documents this needs.",
    "access_changed": "Your access to a source changed while I was answering.",
}
HIDDEN = "This answer is hidden because you no longer have access to one of its sources."
GREETING = "Hello. Ask me anything about the documents you have access to."
_CHITCHAT = re.compile(
    r"(hi|hello|hey|thanks|thank you|good (morning|afternoon|evening))[\s!.,]*", re.IGNORECASE
)
_REFERENCE = re.compile(
    r"^(and|what about|how about)\b|\b(it|that|they|them|those|these|this|he|she)\b",
    re.IGNORECASE,
)


# --- events --------------------------------------------------------------------------


def _stream(tenant_id: uuid.UUID, message_id: uuid.UUID) -> str:
    return f"chat:{tenant_id}:{message_id}"


def sse(event: str, data: dict[str, Any], identifier: str | None = None) -> str:
    head = f"id: {identifier}\n" if identifier else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class Writer:
    def __init__(self, res: Resources, tenant_id: uuid.UUID, message_id: uuid.UUID) -> None:
        self.res, self.key = res, _stream(tenant_id, message_id)

    async def send(self, event: str, data: dict[str, Any]) -> None:
        await self.res.redis.xadd(self.key, {"event": event, "data": json.dumps(data)})
        await self.res.redis.expire(self.key, STREAM_SECONDS)

    async def cancelled(self) -> bool:
        return bool(await self.res.redis.exists(f"{self.key}:cancel"))


async def cancel(res: Resources, tenant_id: uuid.UUID, message_id: uuid.UUID) -> None:
    await res.redis.set(f"{_stream(tenant_id, message_id)}:cancel", 1, ex=STREAM_SECONDS)


async def tail(
    res: Resources, ctx: RequestContext, message_id: uuid.UUID, last_id: str = "0"
) -> AsyncIterator[str]:
    """Events of one answer, from `last_id`, until it finishes. The caller has already
    checked that the message is theirs."""
    key = _stream(ctx.tenant_id, message_id)
    idle = 0
    while True:
        batches: Any = await res.redis_stream.xread({key: last_id}, block=KEEP_ALIVE_MS, count=100)
        if not batches:
            if not await res.redis.exists(key) or idle * KEEP_ALIVE_MS > STALE_SECONDS * 1000:
                # Expired, or the process generating it died: answer from the database.
                async for line in _replay(res, ctx, message_id):
                    yield line
                return
            idle += 1
            yield ": keep-alive\n\n"
            continue
        idle = 0
        for _, entries in batches:
            for identifier, fields in entries:
                last_id = identifier.decode()
                event = fields[b"event"].decode()
                yield sse(event, json.loads(fields[b"data"]), last_id)
                if event in ("answer_complete", "error"):
                    return


async def _replay(res: Resources, ctx: RequestContext, message_id: uuid.UUID) -> AsyncIterator[str]:
    async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
        message = await own_message(db, ctx, message_id)
        if message.status == "streaming":
            message.status = "failed"
        out = (await message_outs(db, ctx, [message]))[0]
    if out.status == "failed":
        yield sse(
            "error",
            {"code": "interrupted", "message": "The answer was interrupted.", "retryable": True},
        )
        return
    yield sse("citations", {"citations": [c.model_dump(mode="json") for c in out.citations]})
    status = {"abstained": "abstained", "cancelled": "cancelled"}.get(out.status, "answered")
    yield sse(
        "answer_complete",
        {"status": status, "confidence": out.confidence, "usage": {}, "content": out.content},
    )


# --- reading -------------------------------------------------------------------------


async def own_conversation(
    db: AsyncSession, ctx: RequestContext, conversation_id: uuid.UUID
) -> Conversation:
    found = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == ctx.user_id,
            Conversation.deleted_at.is_(None),
        )
    )
    if found is None:
        raise HTTPException(404, "Conversation not found")
    return found


async def own_message(db: AsyncSession, ctx: RequestContext, message_id: uuid.UUID) -> Message:
    found = await db.scalar(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.id == message_id,
            Conversation.user_id == ctx.user_id,
            Conversation.deleted_at.is_(None),
        )
    )
    if found is None:
        raise HTTPException(404, "Message not found")
    return found


async def message_outs(
    db: AsyncSession, ctx: RequestContext, messages: list[Message]
) -> list[MessageOut]:
    """Messages with their citations. An answer drawn from a document the reader can no
    longer open is withheld, not just its links."""
    rows = (
        await db.execute(
            select(Citation, Document.title, Chunk.section_path)
            .join(Document, Document.id == Citation.document_id)
            .join(Chunk, Chunk.id == Citation.chunk_id)
            .where(Citation.message_id.in_([m.id for m in messages]))
            .order_by(Citation.marker)
        )
    ).all()
    readable = await permissions.filter_documents(db, ctx, [c.document_id for c, _, _ in rows])
    result = []
    for message in messages:
        mine = [r for r in rows if r[0].message_id == message.id]
        hidden = any(c.document_id not in readable for c, _, _ in mine)
        result.append(
            MessageOut(
                id=message.id,
                created_at=message.created_at,
                conversation_id=message.conversation_id,
                role=message.role,  # type: ignore[arg-type]
                content=HIDDEN if hidden else message.content,
                status=message.status,  # type: ignore[arg-type]
                confidence=message.confidence,
                abstention_reason=message.abstention_reason,
                citations=[]
                if hidden
                else [
                    CitationOut(
                        marker=c.marker,
                        document_id=c.document_id,
                        title=title,
                        page=c.page,
                        section=list(section),
                        quote=c.quote_span,
                        verified=c.verified,
                    )
                    for c, title, section in mine
                ],
            )
        )
    return result


# --- starting ------------------------------------------------------------------------


async def _check_quota(db: AsyncSession, ctx: RequestContext) -> None:
    """The tenant's monthly budgets, in tokens and in money. Row-level security limits the
    sums to this tenant's usage."""
    quota = await db.get(TenantQuota, ctx.tenant_id)
    if quota is None or (
        quota.monthly_token_limit is None and quota.monthly_cost_limit_usd is None
    ):
        return
    tokens, cost = (
        await db.execute(
            select(
                func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0),
                func.coalesce(func.sum(UsageRecord.cost_usd), 0),
            ).where(UsageRecord.created_at >= func.date_trunc("month", func.now()))
        )
    ).one()
    if quota.monthly_token_limit is not None and int(tokens) >= quota.monthly_token_limit:
        raise HTTPException(429, "The monthly usage limit has been reached")
    if quota.monthly_cost_limit_usd is not None and float(cost) >= float(
        quota.monthly_cost_limit_usd
    ):
        raise HTTPException(429, "The monthly spending limit has been reached")


async def start(
    res: Resources,
    ctx: RequestContext,
    client: Client,
    conversation_id: uuid.UUID,
    question: str,
    client_message_id: str,
    regenerate: uuid.UUID | None = None,
) -> uuid.UUID:
    """Record the question and begin answering. Sending the same client_message_id again
    returns the answer already under way. With `regenerate`, that earlier answer's question
    is answered again as a new message, and no question is added."""
    question = guardrails.clean(question)
    if not question and regenerate is None:
        raise HTTPException(422, "The message is empty")
    reply_key = f"reply:{client_message_id}"
    # Claimed before any work: a full process refuses at once rather than queueing.
    release = reliability.lane("answers").take(res.settings.max_concurrent_answers)
    try:
        return await _start(
            res,
            ctx,
            client,
            conversation_id,
            question,
            client_message_id,
            regenerate,
            reply_key,
            release,
        )
    except BaseException:
        release()
        raise


async def _start(
    res: Resources,
    ctx: RequestContext,
    client: Client,
    conversation_id: uuid.UUID,
    question: str,
    client_message_id: str,
    regenerate: uuid.UUID | None,
    reply_key: str,
    release: Callable[[], None],
) -> uuid.UUID:

    async def existing(db: AsyncSession) -> uuid.UUID | None:
        found: uuid.UUID | None = await db.scalar(
            select(Message.id).where(
                Message.conversation_id == conversation_id,
                Message.client_message_id == reply_key,
            )
        )
        return found

    try:
        async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
            conversation = await own_conversation(db, ctx, conversation_id)
            if previous := await existing(db):
                release()
                return previous
            await _check_quota(db, ctx)
            asked = select(Message).where(
                Message.conversation_id == conversation_id, Message.role == "user"
            )
            if regenerate is not None:
                earlier = await own_message(db, ctx, regenerate)
                if earlier.conversation_id != conversation_id or earlier.role != "assistant":
                    raise HTTPException(422, "Only an answer can be regenerated")
                if earlier.status == "streaming":
                    raise HTTPException(409, "The answer is still being written")
                original = await db.scalar(
                    asked.where(Message.id < earlier.id).order_by(Message.id.desc()).limit(1)
                )
                if original is None:
                    raise HTTPException(422, "There is no question to answer again")
                question, asked = original.content, asked.where(Message.id < original.id)
            history = [
                m.content for m in await db.scalars(asked.order_by(Message.id.desc()).limit(3))
            ][::-1]
            filters = Filters()
            if conversation.workspace_id is not None:
                workspace = await library.own_workspace(db, ctx, conversation.workspace_id)
                filters = library.filters_of(workspace.document_filter)
            if regenerate is None:
                db.add(
                    Message(
                        tenant_id=ctx.tenant_id,
                        conversation_id=conversation_id,
                        client_message_id=client_message_id,
                        role="user",
                        content=question,
                    )
                )
                await db.flush()
            answer = Message(
                tenant_id=ctx.tenant_id,
                conversation_id=conversation_id,
                client_message_id=reply_key,
                role="assistant",
                status="streaming",
            )
            db.add(answer)
            conversation.last_message_at = sessions.now()
            if conversation.title == "New conversation":
                conversation.title = question[:80]
            if guardrails.looks_like_injection(question):
                _audit(db, ctx, client, "guardrail.input_flagged", conversation_id)
            await db.flush()
            answer_id = answer.id
    except IntegrityError:
        async with tenant_session(res.sessions, ctx.tenant_id, ctx.user_id) as db:
            if previous := await existing(db):
                release()
                return previous
        raise
    run = Run(res, ctx, client, conversation_id, answer_id, question, history, filters)
    task = asyncio.create_task(run.execute())
    res.tasks.add(task)
    task.add_done_callback(res.tasks.discard)
    task.add_done_callback(lambda _: release())
    return answer_id


def _audit(
    db: AsyncSession,
    ctx: RequestContext,
    client: Client,
    action: str,
    resource_id: uuid.UUID,
    meta: dict[str, Any] | None = None,
) -> None:
    audit.record(
        db,
        tenant_id=ctx.tenant_id,
        actor_user_id=ctx.user_id,
        client=client,
        action=action,
        resource_type="conversation",
        resource_id=resource_id,
        meta=meta,
    )


# --- generating ----------------------------------------------------------------------


def _neutralize(value: str) -> str:
    """Document and question text cannot close its own block and pose as instructions."""
    # Spaces inside the tag ("< /source >") are allowed by some readers, so they are matched too.
    return re.sub(r"<\s*(/?)\s*(sources?|question)\b", r"(\1\2", value, flags=re.IGNORECASE)


def _attribute(value: str) -> str:
    return value.replace('"', "'").replace("<", "(").replace(">", ")")


class Run:
    def __init__(
        self,
        res: Resources,
        ctx: RequestContext,
        client: Client,
        conversation_id: uuid.UUID,
        message_id: uuid.UUID,
        question: str,
        history: list[str],
        filters: Filters | None = None,
    ) -> None:
        self.res, self.ctx, self.client = res, ctx, client
        self.filters = filters or Filters()
        self.conversation_id, self.message_id = conversation_id, message_id
        self.question, self.history = question, history
        self.events = Writer(res, ctx.tenant_id, message_id)
        self.query = question
        self.result: Result | None = None
        self.sources: list[Source] = []
        self.kept: list[citations.Checked] = []
        self.dropped = 0
        self.conflicted = False  # another source disagrees with a released sentence
        self.usage = llm.Usage()
        self.model: ModelRegistry | None = None
        self.prompt_id: uuid.UUID | None = None
        self.started = sessions.now()

    def session(self) -> Any:
        return tenant_session(self.res.sessions, self.ctx.tenant_id, self.ctx.user_id)

    async def execute(self) -> None:
        try:
            await self.events.send(
                "answer_start",
                {
                    "message_id": str(self.message_id),
                    "conversation_id": str(self.conversation_id),
                    "request_id": self.ctx.request_id,
                },
            )
            await self.answer()
        except Exception:
            log.exception("answer_failed", message_id=str(self.message_id))
            telemetry.ANSWERS.labels("failed").inc()
            async with self.session() as db:
                message = await own_message(db, self.ctx, self.message_id)
                message.status = "failed"
            await self.events.send(
                "error",
                {
                    "code": "generation_failed",
                    "message": "The answer could not be generated.",
                    "retryable": True,
                },
            )

    async def answer(self) -> None:
        if _CHITCHAT.fullmatch(self.question):
            await self.events.send("answer_delta", {"text": GREETING})
            await self.finish("complete", GREETING)
            return
        await self.events.send("status", {"stage": "retrieving"})
        self.query = await self.rewrite()
        self.result = await engine.retrieve(
            self.res, self.ctx, self.query, self.filters, config=RETRIEVAL, as_of=date.today()
        )
        self.sources = await self.safe_sources(self.result.selected)
        await self.events.send("retrieval_complete", {"source_count": len(self.sources)})
        if not self.sources or not self.result.sufficient_evidence:
            await self.abstain("insufficient_evidence")
            return
        reason = await self.generate()
        if await self.events.cancelled():
            await self.finish("cancelled", self.text())
        elif not self.kept:
            await self.abstain(reason or "unsupported_answer")
        else:
            await self.finish("complete", self.text())

    def text(self) -> str:
        return " ".join(c.text for c in self.kept)

    async def rewrite(self) -> str:
        """Make a follow-up stand alone, using only the user's own earlier questions: an
        earlier answer might quote a document they can no longer read."""
        referential = len(self.question.split()) <= 4 or _REFERENCE.search(self.question)
        if not self.history or not referential:
            return self.question
        fallback = f"{self.history[-1]} {self.question}"
        async with self.session() as db:
            usable = await models.candidates(db, self.res.settings, local_only=True)
        if not usable:
            return fallback
        model, provider = routing.route(usable, "fast")[0]  # a short rewrite needs no depth
        earlier = "\n".join(f"- {q}" for q in self.history)
        prompt = (
            "Rewrite the last question so it can be understood on its own. Reply with the "
            f"question only.\n\nEarlier questions:\n{earlier}\n\nLast question: {self.question}"
        )
        text = ""
        try:
            async for part in models.provider_for(self.res, provider).stream(
                [{"role": "user", "content": prompt}], model.model_name, 100
            ):
                if isinstance(part, str):
                    text += part
        except llm.LLMError:
            return fallback
        text = text.strip().strip('"').split("\n")[0]
        return text if 0 < len(text) <= 300 else fallback

    async def safe_sources(self, selected: list[Source]) -> list[Source]:
        """Remove sentences that try to instruct the model; keep the rest of the passage."""
        safe, flagged = [], set()
        for source in selected:
            parts = re.split(r"(?<=[.!?])\s+|\n", source.content)
            clean = [p for p in parts if not guardrails.looks_like_injection(p)]
            if len(clean) < len(parts):
                flagged.add(source.candidate.document_id)
                source.content = " ".join(clean).strip()
            if source.content:
                safe.append(source)
        if flagged:
            async with self.session() as db:
                for document_id in flagged:
                    audit.record(
                        db,
                        tenant_id=self.ctx.tenant_id,
                        actor_user_id=self.ctx.user_id,
                        client=self.client,
                        action="guardrail.source_flagged",
                        resource_type="document",
                        resource_id=document_id,
                    )
        return safe

    async def build_prompt(self) -> tuple[list[llm.Message], str, bool]:
        """(messages, system instructions, whether only a local model may see them)."""
        document_ids = [s.candidate.document_id for s in self.sources]
        version_ids = [s.candidate.version_id for s in self.sources]
        async with self.session() as db:
            row = (
                await db.execute(
                    select(PromptVersion.id, PromptVersion.body)
                    .join(PromptTemplate, PromptTemplate.id == PromptVersion.template_id)
                    .where(PromptTemplate.key == "rag.answer", PromptVersion.status == "active")
                    .order_by(PromptTemplate.tenant_id.nulls_last(), PromptVersion.version.desc())
                    .limit(1)
                )
            ).one()
            self.prompt_id = row[0]
            tenant = await db.get(Tenant, self.ctx.tenant_id)
            facts = {
                r[0]: (r[1], r[2])
                for r in await db.execute(
                    select(Document.id, Document.classification, Document.effective_date).where(
                        Document.id.in_(document_ids)
                    )
                )
            }
            sensitive = await db.scalar(
                select(PiiFinding.id)
                .where(
                    PiiFinding.document_version_id.in_(version_ids),
                    PiiFinding.action_taken.contains("block_external_llm"),
                )
                .limit(1)
            )
            external = await db.get(TenantSetting, (self.ctx.tenant_id, "external_llm"))
        system = Template(row[1]).safe_substitute(
            tenant_name=tenant.name if tenant else "your organisation"
        )
        local_only = (
            sensitive is not None
            or any(level >= 3 for level, _ in facts.values())
            or (external is not None and not external.value.get("allowed", True))
        )
        blocks = []
        for source in self.sources:
            candidate = source.candidate
            effective = facts.get(candidate.document_id, (0, None))[1]
            blocks.append(
                f'<source id="{source.label}" title="{_attribute(candidate.title)}" '
                f'section="{_attribute(" > ".join(candidate.section))}" '
                f'effective="{effective or "unknown"}">\n{_neutralize(source.content)}\n</source>'
            )
        user = (
            "<sources>\n"
            + "\n".join(blocks)
            + f"\n</sources>\n<question>{_neutralize(self.query)}</question>"
        )
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return messages, system, local_only

    async def generate(self) -> str | None:
        """Stream the answer, releasing one verified sentence at a time. Returns why nothing
        usable came out, if so."""
        messages, system, local_only = await self.build_prompt()
        async with self.session() as db:
            usable = await models.candidates(db, self.res.settings, local_only)
        if not usable:
            return "no_eligible_model"
        tier = routing.tier_for(self.question, len({s.candidate.document_id for s in self.sources}))
        usable = routing.route(usable, tier)
        log.info("model_routed", tier=tier, model=usable[0][0].model_name)
        await self.events.send("status", {"stage": "generating"})
        passages = [
            citations.Passage(s.label, f"{' > '.join(s.candidate.section)}\n{s.content}")
            for s in self.sources
        ]
        allowed_urls: set[str] = set().union(*(guardrails.urls(s.content) for s in self.sources))

        async def release(sentence: str) -> None:
            if guardrails.leaks_prompt(sentence, system):
                self.dropped += 1
                return
            checked = citations.check(
                guardrails.sanitize(sentence, allowed_urls),
                passages,
                self.res.settings.citation_support_threshold,
            )
            if checked is None:
                self.dropped += 1
                return
            separator = " " if self.kept else ""
            self.conflicted = self.conflicted or bool(checked.conflicts)
            self.kept.append(checked)
            await self.events.send("answer_delta", {"text": separator + checked.text})

        for model, provider in usable:
            buffer, produced = "", False
            try:
                async for part in models.provider_for(self.res, provider).stream(
                    messages, model.model_name, ANSWER_TOKENS
                ):
                    if isinstance(part, llm.Usage):
                        self.usage = part
                        continue
                    produced = True
                    buffer += part
                    if "NOT_FOUND" in buffer and not self.kept:
                        self.model = model
                        return "not_in_sources"
                    sentences, buffer = citations.split(buffer)
                    for sentence in sentences:
                        await release(sentence)
                    if await self.events.cancelled():
                        self.model = model
                        return None
            except llm.LLMError as exc:
                log.warning("model_failed", provider=provider, error=str(exc))
                models.report(provider, ok=False)
                if produced:
                    raise
                continue
            models.report(provider, ok=True)
            self.model = model
            if buffer.strip() and "NOT_FOUND" not in buffer:
                await release(buffer.strip())
            return None
        raise llm.LLMError("no model could answer")

    async def abstain(self, reason: str) -> None:
        text = ABSTENTIONS[reason]
        await self.events.send("answer_delta", {"text": text})
        await self.finish("abstained", text, reason)

    async def finish(self, status: str, content: str, reason: str | None = None) -> None:
        used = {label for c in self.kept for label in c.labels} if status != "abstained" else set()
        cited = [s for s in self.sources if s.label in used]
        confidence = None
        if status == "complete" and self.kept:
            confidence = "partial" if self.dropped or self.conflicted else "supported"
        out: list[CitationOut] = []
        async with self.session() as db:
            # Access may have changed while the model was writing.
            readable = await permissions.filter_documents(
                db, self.ctx, [s.candidate.document_id for s in cited]
            )
            if any(s.candidate.document_id not in readable for s in cited):
                status, reason, cited, confidence = "abstained", "access_changed", [], None
                content = ABSTENTIONS[reason]
            message = await own_message(db, self.ctx, self.message_id)
            message.content, message.status = content, status
            message.confidence, message.abstention_reason = confidence, reason
            message.rewritten_query = self.query if self.query != self.question else None
            message.trace_id = self.ctx.request_id
            message.prompt_version_id = self.prompt_id
            message.latency_ms = int((sessions.now() - self.started).total_seconds() * 1000)
            if self.model is not None:
                self.record_usage(db, message, self.model)
            for source in cited:
                candidate = source.candidate
                best = max(
                    (c for c in self.kept if source.label in c.labels), key=lambda c: c.support
                )
                db.add(
                    Citation(
                        tenant_id=self.ctx.tenant_id,
                        message_id=self.message_id,
                        chunk_id=candidate.chunk_id,
                        document_id=candidate.document_id,
                        document_version_id=candidate.version_id,
                        page=candidate.page_start,
                        quote_span=best.quote,
                        marker=source.label,
                        verified=True,
                        support_score=best.support,
                    )
                )
                out.append(
                    CitationOut(
                        marker=source.label,
                        document_id=candidate.document_id,
                        title=candidate.title,
                        page=candidate.page_start,
                        section=candidate.section,
                        quote=best.quote,
                        verified=True,
                    )
                )
            self.record_retrieval(db)
            _audit(
                db,
                self.ctx,
                self.client,
                "chat.answer",
                self.conversation_id,
                {"status": status, "reason": reason, "sources": len(cited)},
            )
        telemetry.ANSWERS.labels(status).inc()
        telemetry.ANSWER_SECONDS.observe((sessions.now() - self.started).total_seconds())
        if self.model is not None:
            name = self.model.model_name
            telemetry.LLM_TOKENS.labels(name, "input").inc(self.usage.input_tokens)
            telemetry.LLM_TOKENS.labels(name, "output").inc(self.usage.output_tokens)
        await self.events.send("citations", {"citations": [c.model_dump(mode="json") for c in out]})
        event_status = {"complete": "answered"}.get(status, status)
        await self.events.send(
            "answer_complete",
            {
                "status": "partial" if confidence == "partial" else event_status,
                "confidence": confidence,
                "usage": {
                    "input_tokens": self.usage.input_tokens,
                    "output_tokens": self.usage.output_tokens,
                },
                "content": content,
            },
        )

    def record_usage(self, db: AsyncSession, message: Any, model: ModelRegistry) -> None:
        tokens = self.usage
        cost = (
            tokens.input_tokens * float(model.cost_input_per_1k)
            + tokens.output_tokens * float(model.cost_output_per_1k)
        ) / 1000
        message.model_id = model.id
        message.input_tokens = tokens.input_tokens
        message.output_tokens = tokens.output_tokens
        message.cost_usd = cost
        db.add(
            UsageRecord(
                tenant_id=self.ctx.tenant_id,
                user_id=self.ctx.user_id,
                department_id=self.ctx.department_id,
                message_id=self.message_id,
                purpose="chat",
                model_id=model.id,
                input_tokens=tokens.input_tokens,
                output_tokens=tokens.output_tokens,
                cost_usd=cost,
            )
        )

    def record_retrieval(self, db: AsyncSession) -> None:
        if self.result is None:
            return
        selected = {s.candidate.chunk_id for s in self.result.selected}
        for rank, candidate in enumerate(self.result.candidates[:20], start=1):
            final = "reranked" if candidate.rerank_score is not None else "fused"
            stages = [(final, rank, candidate.score)]
            if candidate.vector_rank is not None:
                stages.append(("vector", candidate.vector_rank, candidate.vector_score or 0.0))
            if candidate.keyword_rank is not None:
                stages.append(("keyword", candidate.keyword_rank, candidate.keyword_score or 0.0))
            if candidate.chunk_id in selected:
                stages.append(("selected", rank, candidate.score))
            db.add_all(
                MessageRetrieval(
                    tenant_id=self.ctx.tenant_id,
                    message_id=self.message_id,
                    chunk_id=candidate.chunk_id,
                    stage=stage,
                    rank=position,
                    score=score,
                )
                for stage, position, score in stages
            )
