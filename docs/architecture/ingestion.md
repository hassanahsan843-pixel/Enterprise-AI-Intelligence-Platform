# Document ingestion

```
upload -> outbox -> relay -> RabbitMQ -> validate, extract, clean, classify, chunk,
                                         embed, index, quality, publish
```

A document is searchable only after `publish`, which switches versions in one transaction.

## Guarantees

- Messages may arrive twice: each stage has a unique job per version, and running a stage again
  produces identical rows.
- A temporary error is retried up to five times, then the version is `failed` and can be retried
  from `POST /api/v1/admin/pipelines/jobs/{id}/retry`.
- Files with malware, zip bombs, password protection or content that does not match their name
  go to the quarantine bucket.
- Parsers run in a separate parser service (`app/ingestion/parser_service.py`): the worker
  streams the file to it and receives the text. The service is on a network only the worker can
  reach and with no route out (Compose `internal` network; Kubernetes ingress and egress
  policies), holds no credentials, runs as an unprivileged user with no capabilities on a
  read-only filesystem, and still parses each file in a child process with CPU, memory and time
  limits.
- Without a virus scanner, files wait. They are never accepted unscanned.
- Access, classification and deletion changes update search rows in the same transaction.

## Formats

PDF (with OCR for scanned pages), DOCX, PPTX, XLSX, CSV, TXT, Markdown, HTML, EML, PNG, JPEG.
Email attachments are not extracted. PDF reading uses `pdfplumber` and `pypdfium2`, chosen over
PyMuPDF because PyMuPDF is AGPL-licensed.

## Chunking

`StructureAwareChunker` keeps sections apart and repeats table headers. Token counts are an
estimate, not the embedding model's tokenizer. Each chunk is embedded with its title and section
as context.

## Sensitive data

Email addresses, phone numbers, card numbers, IBANs, US SSNs and CNICs are detected by pattern
and counted per version; values are never stored. The tenant setting `pii_policy` takes
`block_external_llm` (default), `raise_classification` or `allow`. Names and addresses are not
detected.

## Not built yet

| Item | Note |
|---|---|
| Cloud connectors (SharePoint, Drive, OneDrive, API, database) | configurable; sync refused (422) without credentials and network. Folder (under `EAP_CONNECTOR_ROOT`) and S3 (buckets in `EAP_CONNECTOR_BUCKETS`) connectors sync incrementally by SHA-256 |
| LLM or model-based classification | Phase 11; type is guessed from the title |
| Parent-child and semantic chunking | compare during retrieval evaluation |
| Redacting sensitive text in the index | later |
| Notifying the uploader of a rejection | status and audit log only |
