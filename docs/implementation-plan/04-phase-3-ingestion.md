# Phase 3 — Document Ingestion Pipeline (≈3 weeks)

**Goal:** any supported file (upload or connector) becomes permission-aware, versioned, searchable chunks with embeddings and keyword index — through independent, idempotent, retryable, observable stages. A document is visible to search **only** after `published`.

## 3.1 Pipeline architecture

```
API (upload) ──tx──> documents + document_versions + outbox_event(version.uploaded)
                                   │
                      outbox relay (worker) publishes to RabbitMQ
                                   │
  queue: ingest.validate → ingest.extract → ingest.clean → ingest.classify → ingest.pii
       → ingest.chunk → ingest.enrich → ingest.embed → ingest.index → ingest.quality → ingest.publish
  failures → retry with backoff (max 5) → DLQ ingest.dead → status failed + admin alert
```

### Stage contract (`app/ingestion/pipeline.py`)
```python
class Stage(Protocol):
    name: ClassVar[str]             # "extract"
    version: ClassVar[str]          # "extract-pdf@1.3.0" — bump on behaviour change
    next_stage: ClassVar[str | None]
    async def run(self, ctx: StageContext) -> StageResult: ...

# Runner responsibilities (same for every stage):
# 1. idempotency_key = f"{version_id}:{stage.name}:{stage.version}" → skip if succeeded
# 2. insert document_jobs row (running), set lifecycle status
# 3. load inputs from manifest output_ref (object storage), never from previous process memory
# 4. run stage; write outputs to object storage at deterministic keys
# 5. in ONE transaction: update manifest, job=succeeded, outbox event for next stage
# 6. on exception: classify retryable (timeouts, 5xx, connection) vs permanent (corrupt, unsupported)
#    retryable → raise for Dramatiq retry (exp backoff 10s..10min); permanent → failed/quarantine
# 7. emit OTel span + metrics (stage_duration_seconds, stage_failures_total)
```
Deterministic output keys: `derived/{tenant}/{doc}/{version}/{stage}/{stage_version}/…` so re-runs overwrite rather than duplicate.

### Transactional outbox
`outbox_events` written in the same DB transaction as state changes. `workers/outbox_relay.py` polls `SELECT … FOR UPDATE SKIP LOCKED WHERE published_at IS NULL LIMIT 100`, publishes with publisher confirms, sets `published_at`. Consumers are idempotent so at-least-once delivery is safe.

Queues are separated so heavy stages scale independently: `ingest.extract` (CPU/OCR), `ingest.embed` (model-server bound), others on `ingest.default`.

## 3.2 Stages in detail

### S1 Intake (API, synchronous)
- `POST /documents` multipart stream → compute SHA-256 while streaming to `eap-originals/{tenant}/{doc}/{version}/original` (never buffer whole file in memory).
- Inputs: file, title, department_id, document_type, classification, ACL entries, tags, effective/expiry dates.
- Checks before accepting: permission `documents.upload`, uploader may only assign classification ≤ own clearance, size ≤ tenant limit (default 100 MB), declared MIME in allowlist, storage quota.
- Dedup: same `(tenant, sha256)` already published → return `409` with existing document link, or create new version if user chose "replace".
- Response `202 Accepted` with document id + status URL.

### S2 Validate
- Magic-byte MIME detection (`python-magic`/`filetype`); mismatch with extension → reject.
- ClamAV scan via `clamd` INSTREAM.
- Corruption/encryption checks: open with the parser library in a sandboxed subprocess with timeout; password-protected PDF/Office → reject `encrypted_document`.
- Zip-bomb protection for DOCX/PPTX/XLSX (they are zips): max uncompressed size and ratio.
- Rejections: move object to `eap-quarantine`, status `rejected`, reason code, audit + notify uploader.

### S3 Extract (parsers produce one common structure)
```python
class ExtractedDocument(BaseModel):
    pages: list[Page]            # Page(number, blocks: list[Block], width, height)
    metadata: dict               # author, created, title from file properties
    language: str | None
class Block(BaseModel):
    type: Literal["heading","paragraph","list","table","image","caption","footer","header","code"]
    text: str
    level: int | None            # heading level
    bbox: tuple[float,float,float,float] | None
    table: list[list[str]] | None
    page: int
```
| Format | Library | Notes |
|---|---|---|
| PDF (digital) | PyMuPDF (`page.get_text("dict")`) | font-size → heading detection, columns via block x-ordering, tables via `page.find_tables()` |
| PDF (scanned) | Detect: < 50 chars/page text layer → render 300 dpi → Tesseract (`--psm 3`, lang from tenant) | store per-page OCR confidence |
| DOCX | python-docx | paragraph styles `Heading N` → headings; tables → table blocks |
| PPTX | python-pptx | slide = page; title placeholder = heading; notes appended |
| XLSX / CSV | openpyxl / pandas | each sheet → table blocks, max rows per block; header row detection |
| HTML | BeautifulSoup + `readability-lxml` | strip nav/script; h1–h6 → headings |
| Markdown | `markdown-it-py` | AST → blocks |
| TXT | chardet → decode | paragraph split on blank lines |
| Email (.eml/.msg) | `email` stdlib / `extract-msg` | headers as metadata, attachments become child documents |
| Images | Tesseract OCR + optional vision-LLM caption (Phase 11) | |
| Audio/Video | faster-whisper transcription; ffmpeg keyframes (Phase 11) | |

Parsers run in a subprocess with CPU-time and memory limits (`resource` limits on Linux workers) to contain malicious files. Output `extracted.json` stored as artifact.

### S4 Clean & normalize
- Unicode NFKC, fix mojibake (`ftfy`), de-hyphenate line breaks, collapse whitespace.
- Repeated header/footer removal: lines appearing on > 60% of pages at the same position → mark as header/footer.
- Page-number artifacts removed; OCR low-confidence words flagged, not deleted.
- Tables normalized to Markdown for text representation; original grid kept in block.
- Output `normalized.json`; the original file is never modified.

### S5 Classify & metadata
- Rule-based first: filename patterns, source folder, connector metadata, document properties.
- Then LLM/zero-shot classifier (Phase 11 replaces with fine-tuned model) proposes `document_type`, `department`, topics, effective date, summary.
- **Safety rule:** generated metadata may only *narrow* access. If generated classification > declared classification, raise classification and flag for review; never lower classification or widen ACL automatically.
- Detect language (`lingua`/`fasttext-langdetect`).

### S6 PII detection
- Presidio analyzer with built-in + custom recognizers (national ID formats for your region, IBAN, employee IDs).
- Store **counts and types** in `pii_findings`, never the values.
- Tenant policy actions: `allow`, `mask_in_logs`, `block_external_llm` (sets `chunk.metadata.private_only=true`, forcing private model routing), `raise_classification`, `redact_in_index` (stores anonymized text in `content`, original in encrypted artifact for authorized preview).

### S7 Chunk — strategies behind one interface
```python
class Chunker(Protocol):
    version: str
    def chunk(self, doc: NormalizedDocument, cfg: ChunkConfig) -> list[ChunkDraft]: ...
```
Implement:
1. `FixedTokenChunker` (size 400, overlap 50 tokens) — baseline.
2. `RecursiveChunker` (paragraph → sentence → token).
3. **`StructureAwareChunker` (default)** — walks heading tree; each section becomes a chunk if ≤ max tokens, else recursively split with overlap; never crosses top-level section boundaries; tables chunked by row groups with header repeated; `section_path` = `["Employee Handbook","3. Annual Leave","3.2 Requests"]`.
4. `ParentChildChunker` — parent = section (≤ 2,000 tokens, not embedded), children = 200–400-token pieces (embedded) with `parent_chunk_id`.
5. `SemanticChunker` — split where adjacent-sentence embedding similarity drops below percentile threshold (experimental).

Token counting uses the embedding model's tokenizer. Each chunk records `page_start/page_end`, `heading`, `section_path`, `chunk_type`, `content_hash`.

### S8 Enrich
- Contextual header prepended **for embedding only** (stored separately as `embed_text`):
  `Document: {title} | Dept: {dept} | Section: {section_path} | Type: {doc_type}\n\n{content}`.
- Optional (flag, measured in eval): LLM-generated one-sentence chunk summary, keywords, named entities (spaCy), questions-this-chunk-answers.
- Denormalize `acl_principals`, `classification`, `department_id`, `effective_date` onto each chunk.

### S9 Embed
- Batch 64 texts per call to model-server (`/embed`), concurrency limited per worker.
- Validate: vector count == chunk count, dimension == registry `dim`, no NaN, L2-normalize.
- Cache by `(embedding_model_id, sha256(embed_text))` in `embedding_cache` table → re-processing unchanged chunks costs nothing.
- Tag every row with `embedding_model_id`.

### S10 Index
- One transaction: insert chunks (`is_active=false`) + embeddings; `tsv` is a generated column:
  `to_tsvector(regconfig_for(language), coalesce(heading,'') || ' ' || content)` with weights (heading A, content B).
- Upsert semantics via `unique(document_version_id, ordinal)` → idempotent.

### S11 Quality validation
Checks (all must pass, else `failed` with reason): ≥ 1 chunk; no empty chunks; token counts within bounds; embeddings exist for every chunk with correct dim; tsv non-null; ACL principals non-empty; metadata required fields present; duplicate content_hash ratio < threshold; extraction coverage (extracted chars / expected) above threshold for digital PDFs. Store a `quality_report` artifact.

### S12 Publish (atomic switch)
One transaction:
1. new version chunks `is_active = true`;
2. previous version chunks `is_active = false`, previous version `superseded_at = now()`;
3. `documents.current_version_id`, status `published`;
4. invalidate Redis caches tagged with `doc:{id}`;
5. outbox `document.published`.

## 3.3 Updates, re-processing, deletion
- **New version:** same pipeline; old version stays searchable until the new one publishes (zero downtime).
- **Re-process** (parser/chunker/embedding upgrade): admin triggers per document, department or tenant; the stage runner skips stages whose `(stage, version)` already succeeded.
- **Embedding model migration:** create new model in registry (status `candidate`) → backfill job embeds all active chunks into the new table/index → run eval comparing models → flip `is_default` atomically → drop old embeddings after grace period.
- **Deletion:** `DELETE /documents/{id}` → in one transaction set `deleted_at`, status `deleting`, all chunks `is_active=false` (**immediately unretrievable**) → async job deletes embeddings, chunks, artifacts, originals, cache entries, export references → status `deleted`, audit. Backups: documented retention window after which deleted data ages out (doc in `docs/security/data-retention.md`).
- **ACL change:** update `document_acl` → recompute `acl_principals` on chunks in the same transaction (no re-embedding needed).

## 3.4 Connectors
```python
class Connector(Protocol):
    async def list_changes(self, cursor: str | None) -> tuple[list[RemoteItem], str]
    async def fetch(self, item: RemoteItem) -> AsyncIterator[bytes]
    async def get_permissions(self, item: RemoteItem) -> list[AclEntry]
```
- V1: `UploadConnector`, `FolderWatchConnector` (dev), `HttpApiConnector` (generic JSON API).
- V2: `SharePointConnector` / `OneDriveConnector` (Microsoft Graph delta queries + permissions), `GoogleDriveConnector` (changes API + permissions), `DatabaseConnector` (SQL → row documents).
- Source ACLs mapped to platform principals via group mappings; unmapped principals → document restricted to admins + flagged.
- Scheduled sync via cron worker; `connector_sync_runs` records counts and errors; deletions at source propagate.

## 3.5 Admin pipeline visibility
- `GET /admin/pipelines/jobs?status=failed&stage=extract`, per-document stage timeline from manifest, retry button, DLQ view, throughput and failure metrics.

## 3.6 Tests
- Unit: each parser against fixture files in `backend/tests/fixtures/docs/` (two-column PDF, scanned PDF, table-heavy XLSX, DOCX with headings, PPTX with notes, malformed/encrypted/zip-bomb files); header/footer removal; every chunker (property test: concatenated chunks cover all text, no chunk exceeds max tokens); PII recognizers; quality checks.
- Integration (testcontainers: postgres, rabbitmq, minio): upload → published end-to-end with `FakeEmbeddingProvider`; kill worker mid-stage → retry completes without duplicate chunks; same upload twice → dedup; delete → 0 retrievable chunks within the request.
- Golden chunking snapshots for 5 reference documents (review diffs when chunker version changes).

## 3.7 Exit gate
- [ ] All 8 initial formats + scanned PDF ingest successfully from fixtures.
- [ ] Re-running any stage produces identical rows (idempotency test).
- [ ] Malware test file (EICAR) quarantined; zip bomb rejected; encrypted file rejected.
- [ ] Deleted document returns zero chunks from retrieval immediately.
- [ ] Ingestion of 1,000 mixed docs completes with < 1% failures and every failure visible in admin with a reason code.
