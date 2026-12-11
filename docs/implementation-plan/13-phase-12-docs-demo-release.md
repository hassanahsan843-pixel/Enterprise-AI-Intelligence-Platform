# Phase 12 — Documentation, Demo and Release (continuous; ≈1 week to finalize)

**Goal:** the evidence package that proves the platform works, and a release process with a clear definition of done.

## 12.1 Documentation set (`docs/`)
| Document | Must demonstrate | Produced in phase |
|---|---|---|
| `architecture/overview.md` + C4 diagrams (context, container, component) | full system and interactions, both pipelines | 0 → updated each phase |
| `architecture/erd.png` + `database.md` | schema, constraints, indexes, RLS, partitioning choices | 1 |
| `api/openapi.json` + `api/contract.md` | endpoints, schemas, errors, SSE event spec | 1, 5 |
| `decisions/ADR-*.md` | why each technology/architecture choice | all |
| `ingestion/specification.md` | stages, parsers, chunking strategy and evidence, embedding strategy, versioning | 3 |
| `ai/models.md` (model cards) | model selection, versions, limits, data policy | 5, 11 |
| `ai/prompts.md` | prompt versions, changes, eval evidence per version | 5 |
| `evaluation/retrieval-report.md` | Recall@K, MRR, nDCG overall + per category + experiments | 4, 8 |
| `evaluation/generation-report.md` | faithfulness, relevance, citation precision/recall, abstention, judge calibration | 5, 8 |
| `security/threat-model.md`, `security/test-report.md`, `security/redteam-report.md`, `security/data-retention.md` | threats, controls, OWASP LLM Top 10 mapping, results | 2, 8 |
| `testing/load-test-report.md`, `testing/chaos-report.md` | throughput, latency, failure behaviour | 8, 10 |
| `deployment/guide.md` | reproducible local + cloud setup | 0, 10 |
| `runbooks/*.md`, `monitoring/guide.md` | dashboards, alerts, troubleshooting | 9 |
| `failure-analysis.md` | real failures found during the build, root causes, fixes | continuous |
| `governance/nist-ai-rmf.md` | Govern / Map / Measure / Manage mapping | 8 |
| `limitations.md` | what the platform does not and cannot claim (blueprint §19) | 12 |
| `README.md` (root) | 2-minute overview, screenshot/GIF, quick start, architecture image, key metrics table | 12 |

Keep a `CHANGELOG.md` (Keep a Changelog format) from Phase 0.

## 12.2 Demo script (10 steps, rehearse until < 15 min)
Prepare: staging deployed, seeded tenants Acme & Globex, personas (Acme HR employee, Acme finance analyst, Acme admin, Globex employee), Grafana and admin tabs open.
1. **Ingestion:** as admin upload `Leave_Policy_2026.pdf` → watch pipeline timeline stage by stage → open manifest showing parser/chunker/embedding versions.
2. **Knowledge view:** show chunks with section paths, pages, ACL principals, PII findings counts.
3. **Retrieval:** in Answer inspector, show vector vs keyword candidates, RRF fusion, rerank reordering.
4. **Grounded answer:** employee asks "How many days of annual leave do I get and how do I request it?" → streaming, verified citations → click citation opens PDF at page with highlight.
5. **Abstention:** "What is our undocumented bonus policy?" → abstains with reason.
6. **Access control:** Acme employee asks about CEO salary → not retrieved; Globex user asks Acme's refund policy → nothing; show audit log denials.
7. **Prompt injection:** ask with injection; show injected document flagged and tool call blocked.
8. **Agentic workflow:** "Compare our 2025 and 2026 leave policies and generate a report" → step progress → approval → DOCX with citations.
9. **Evaluation dashboard:** latest run metrics vs gates, per-category, comparison between two prompt versions.
10. **Reliability:** kill a worker mid-ingestion and an API pod mid-stream → recovery; show canary rollback recording and Grafana alerts/cost dashboard.

Record a 5-minute video version for the portfolio.

## 12.3 Release checklists

### Version 1 (end of Phases 0–6 + 8)
- [ ] Authentication (local + OIDC + MFA), RBAC/ABAC, sessions
- [ ] Multi-tenancy with RLS; IDOR sweep 0 failures
- [ ] Ingestion of 8 formats + scanned PDF; lifecycle visible to admins
- [ ] Structure-aware chunking + embeddings + keyword index, versioned
- [ ] Hybrid retrieval with RRF + cross-encoder reranking
- [ ] Grounded streaming chat with verified citations and abstention
- [ ] Conversation history, feedback, export, search, workspaces
- [ ] Core admin pages: users, roles, departments, documents, pipelines, models, prompts, evaluations, audit, cost
- [ ] Evaluation framework + golden dataset; all gates pass
- [ ] Prompt-injection and data-leakage test suites pass
- [ ] Docker Compose deployment + CI
**V1 is not complete if tenant isolation, access control, citation correctness or evaluation are failing — regardless of other features.**

### Version 2 (adds Phases 7, 9, 10)
- [ ] Complete admin dashboard (monitoring, security, answer inspector, connectors, policies simulator)
- [ ] Model & prompt registry with gated activation, fallback chains
- [ ] Agentic workflows (comparison, multi-summary, report, analytics, contradiction) with human approval
- [ ] Full observability: traces, metrics, logs, dashboards, alerts, cost accounting
- [ ] Production Kubernetes via Terraform + Argo CD, canary + rollback, backups + restore drill
- [ ] SharePoint/Drive connectors

### Advanced (Phase 11)
- [ ] Fine-tuned classifier and/or reranker with write-ups
- [ ] Intelligent model routing with measured savings
- [ ] GraphRAG and/or multimodal RAG
- [ ] Drift monitoring

## 12.4 Definition of done (applies to every task)
Code reviewed · typed · unit/integration tests added · security implications considered (authz check, tenant scoping, input validation, no content in logs) · telemetry added (span + metrics) · docs/ADR updated · eval run if AI behaviour changed · CI green · deployed to staging.

## 12.5 Interview talking points to prepare (from `limitations.md`)
Why citations ≠ proof and how verification works · why the LLM never authorizes · why low temperature doesn't remove hallucinations · vector similarity ≠ relevance (hence reranking + eval) · fine-tuning vs RAG · RLS + app authz defence in depth · why a modular monolith · what you measured, what failed, and what you changed because of the numbers.
