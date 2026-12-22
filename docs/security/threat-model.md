# Threat model

What is protected: documents, conversations, business figures, credentials and the audit log of
each tenant. Trust boundaries: browser → web proxy → API → data stores; API → language model;
uploaded files → workers.

| Threat | Defence | Checked by | What remains |
|---|---|---|---|
| One tenant reads another's data | Forced row-level security; `tenant_id` on every row; triggers on cross-references | `tests/security` (every route with an `{id}`), database tests | A new table without RLS; the owner and superuser roles bypass it |
| A user reads a document they may not | Backend filter in SQL for lists, search, citations, workflow results and exports | permission property test, retrieval evaluation (0 unauthorized) | Text already quoted into a saved file leaves our control |
| Prompt injection in a document | Documents are data in the prompt, defused so they cannot close their block (spacing included); the model has no tools and cannot act; citations verified | guardrail and answer tests, `test_a_planted_document_cannot_break_out_of_its_source_block` | A model can still be misled in wording |
| Data sent to an external model | Local model by default; `external_llm` setting and per-document restriction | generation tests | Operator misconfiguration |
| SQL injection | Bound parameters only; analytics are fixed templates | `tests/security`, workflow tests | Raw SQL added later |
| Cross-site request forgery, clickjacking, script injection | `SameSite` cookie, CSRF token, `X-Frame-Options`, nonce-based Content-Security-Policy on every page (`frontend/src/proxy.ts`), `default-src 'none'` on API answers | auth tests, `proxy.test.ts`, browser check that the app and WebGL run with no CSP violations | Styles allow inline values (the animation library writes style attributes) |
| Flooding someone's inbox with reset mails | Per-address limit plus at most 3 reset mails per account per hour, silently | `test_reset_mails_are_capped_per_account_without_saying_so` | |
| Stolen or forged session | Opaque token, only its digest stored, idle and absolute expiry, MFA for admins | auth tests | No device binding |
| Password guessing | Argon2id, rate limits, growing lockout | auth tests | Per-IP limits are coarse behind the proxy |
| Malicious upload | Type check, ClamAV, size limits; parsing in a separate parser service on a network with no route anywhere, no credentials, read-only filesystem, no capabilities, plus per-parse CPU/memory/time limits | ingestion tests; probe from inside the parser container (database, queue, storage, model server, internet all unreachable) | A parser exploit can still return false text for that one file |
| Spreadsheet formula injection in exports | Cells starting `= + - @` are escaped | workflow tests | |
| Internal endpoints exposed | The web proxy forwards only `/api` and `/healthz` | manual check | Port 8000 must stay private in a deployment |
| Secrets in the repository | `.env` ignored, gitleaks in CI | CI | |
| Development settings in production | Start-up refuses staging/production with development passwords, keys, http URLs, wildcard or local CORS origins, untrusted transport, the fake embedder, scanning off or debug logging (`deployment_problems`) | `test_keys_and_config.py` | Checks values, not where they came from |
| One leaked key opens everything | Separate, versioned keys for CSRF and MFA encryption (derived per purpose with HKDF when not configured), rotation with `python -m app.cli.rotate_keys` | `test_keys_and_config.py` | No hardware-backed KMS; keys are read from settings or mounted files |

| Connector reading outside its source, or another organization's files | Folders must resolve (links followed) inside `EAP_CONNECTOR_ROOT/<tenant id>/`; links found while walking are skipped; S3 objects are listed only under `<tenant id>/` in a bucket on `EAP_CONNECTOR_BUCKETS`, and `..` in a prefix is refused, so neither the platform's buckets nor a neighbour's files are readable | `test_library_api.py` (`../..`, a neighbour's folder, an absolute path, `..` prefixes and the platform bucket refused; S3 listing confined to the prefix) | Files placed under the wrong organization's folder by an operator |
| Reading a conversation through sharing | Shares name an existing, active user, group or department of the same tenant (email lookup is tenant-scoped by RLS); shared readers cannot change, regenerate or continue it; bookmarks disappear when access does | `test_library_api.py` | |
| Overload or a failing dependency | Per-process lanes refuse answers and searches past a bound (503, Retry-After); circuit breakers on the model server and parser; Redis calls time out after 2 s; search falls back to keywords | `test_reliability.py`, `evaluation/chaos/chaos.py` (10 checks) | Lanes are per process, not cluster-wide |

Not done: an external penetration test. Done on the development stack: a ZAP baseline scan
(0 failures; accepted warnings in `.zap/rules.tsv`) and dependency and image scanning
(pip-audit, pnpm audit, Trivy) in CI.
