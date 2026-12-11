# Threat model

What is protected: documents, conversations, business figures, credentials and the audit log of
each tenant. Trust boundaries: browser → web proxy → API → data stores; API → language model;
uploaded files → workers.

| Threat | Defence | Checked by | What remains |
|---|---|---|---|
| One tenant reads another's data | Forced row-level security; `tenant_id` on every row; triggers on cross-references | `tests/security` (every route with an `{id}`), database tests | A new table without RLS; the owner and superuser roles bypass it |
| A user reads a document they may not | Backend filter in SQL for lists, search, citations, workflow results and exports | permission property test, retrieval evaluation (0 unauthorized) | Text already quoted into a saved file leaves our control |
| Prompt injection in a document | Documents are data in the prompt; the model has no tools and cannot act; citations verified | guardrail and answer tests | A model can still be misled in wording |
| Data sent to an external model | Local model by default; `external_llm` setting and per-document restriction | generation tests | Operator misconfiguration |
| SQL injection | Bound parameters only; analytics are fixed templates | `tests/security`, workflow tests | Raw SQL added later |
| Cross-site request forgery, clickjacking | `SameSite` cookie, CSRF token, `X-Frame-Options` | auth tests | No Content-Security-Policy yet |
| Stolen or forged session | Opaque token, only its digest stored, idle and absolute expiry, MFA for admins | auth tests | No device binding |
| Password guessing | Argon2id, rate limits, growing lockout | auth tests | Per-IP limits are coarse behind the proxy |
| Malicious upload | Type check, ClamAV, size limits, parsing in workers | ingestion tests | Parser vulnerabilities; workers are not sandboxed |
| Spreadsheet formula injection in exports | Cells starting `= + - @` are escaped | workflow tests | |
| Internal endpoints exposed | The web proxy forwards only `/api` and `/healthz` | manual check | Port 8000 must stay private in a deployment |
| Secrets in the repository | `.env` ignored, gitleaks in CI | CI | Development defaults must not reach production |

Not done: an external penetration test, a ZAP or similar scan, and dependency vulnerability
scanning in CI.
