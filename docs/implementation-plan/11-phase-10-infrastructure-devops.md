# Phase 10 — Infrastructure, Kubernetes, CI/CD and Reliability (≈2 weeks)

**Goal:** reproducible, automated deployment to a cloud Kubernetes cluster with GitOps, secrets management, autoscaling, health probes, backups, rollback and documented disaster recovery.

## 10.1 Container images (`infrastructure/docker/`)
| Image | Base | Notes |
|---|---|---|
| `eap-backend` | `python:3.12-slim` multi-stage (uv build → runtime) | non-root UID 10001, read-only root FS, `tini`, one image, different commands for api / worker-ingestion / worker-default / worker-agents / outbox-relay / migrations |
| `eap-parser-worker` | backend + tesseract, poppler, libmagic, ffmpeg | heavier image only for extract queue |
| `eap-model-server` | `python:3.12-slim` (CPU) and `nvidia/cuda` runtime variant (GPU) | models pre-pulled at build or init container into PVC |
| `eap-frontend` | `node:20-alpine` → Next.js `output: standalone` | |
Image hygiene: pinned digests, SBOM (Syft), signed with Cosign, Trivy scan (fail on HIGH/CRITICAL with fix available), `.dockerignore`.

## 10.2 Kubernetes (Helm chart `infrastructure/kubernetes/helm/eap/`)
| Workload | Kind | Replicas / scaling | Probes |
|---|---|---|---|
| frontend | Deployment | 2–6, HPA CPU 70% | readiness `/api/health` |
| backend-api | Deployment | 3–20, HPA CPU 60% + custom metric in-flight SSE streams | startup `/healthz` (up to 60 s), liveness `/healthz`, readiness `/readyz` (DB+Redis only — not LLM provider, to avoid cascading failures) |
| worker-ingestion / worker-extract | Deployment | 1–20, **KEDA** ScaledObject on RabbitMQ queue length | liveness via heartbeat file |
| worker-agents | Deployment | 1–10, KEDA on `workflows` queue | |
| outbox-relay | Deployment | 2 (leader election via PG advisory lock) | |
| model-server | Deployment | 1–N, GPU node pool optional, HPA on latency | startup probe long (model load) |
| migrations | Job (Helm pre-upgrade hook) | | |
| reprocess | Job (templated, on demand) | | |
| connector-sync, eval-nightly, retention-cleanup, partition-maintenance, backup-verify | CronJob | | |

Every pod: resource requests/limits, `PodDisruptionBudget`, topology spread across zones, `securityContext` (runAsNonRoot, drop ALL caps, seccomp RuntimeDefault), graceful shutdown (`preStop` sleep 10s + SIGTERM handling: API stops accepting new SSE, finishes in-flight up to 60 s; workers ack only after completion).
Networking: Ingress (NGINX or cloud LB) + cert-manager TLS; **NetworkPolicies** default-deny, explicit allows (frontend→api, api→pg/redis/rabbit/minio/model-server/egress to LLM providers only via egress gateway/allowlist).
Config: ConfigMaps for non-secrets; **External Secrets Operator** syncing from AWS Secrets Manager / Azure Key Vault / GCP Secret Manager.

Stateful services:
- **Production:** managed PostgreSQL with pgvector (RDS/Aurora PG 16, Azure Flexible Server, Cloud SQL) with HA + PITR; managed Redis (ElastiCache/Azure Cache); S3/Blob/GCS; Amazon MQ for RabbitMQ or RabbitMQ Cluster Operator.
- **Local/staging-on-kind:** CloudNativePG operator, Bitnami Redis, RabbitMQ operator, MinIO.

## 10.3 Terraform (`infrastructure/terraform/`)
Modules: `network` (VPC, private subnets, NAT), `k8s` (EKS/AKS/GKE + node pools: general, workers, gpu-optional), `database` (PG + parameter group enabling pgvector, backups, PITR), `cache`, `storage` (buckets with SSE-KMS, versioning, lifecycle rules, block public access), `mq`, `secrets`, `iam` (workload identity / IRSA per service account, least privilege), `dns`, `monitoring` (managed Prometheus/Grafana optional).
Environments: `envs/dev`, `envs/staging`, `envs/prod` with remote state (S3 + DynamoDB lock or equivalent). `terraform plan` in PR, `apply` on merge for dev/staging, manual approval for prod. `tfsec`/Trivy IaC scan in CI.

Cost-conscious student option: a single small managed cluster + managed PG for staging, scale to zero overnight; or k3s on one VM. Document whichever you actually run.

## 10.4 CI/CD (GitHub Actions + Argo CD)
```
PR:    lint (ruff, mypy, eslint, tsc) → unit → integration (testcontainers) → security scans
       (semgrep, bandit, pip-audit, pnpm audit, gitleaks, trivy fs/IaC) → AI smoke eval (if AI paths changed)
       → build images (no push) → helm lint + kubeconform
main:  all of the above → build & push signed images (tag = git sha) → update image tags in
       gitops repo/folder (infrastructure/kubernetes/envs/staging) → Argo CD syncs staging
       → post-deploy: migrations job, smoke API tests, Playwright E2E, full eval (nightly)
release: tag vX.Y.Z → manual approval (GitHub Environment "production") → promote same image digests
       to prod values → Argo Rollouts canary 10% → 50% → 100% with analysis (error rate, p95, TTFT,
       abstain rate from Prometheus) → auto-rollback on failed analysis
```
Database migrations follow **expand → migrate → contract** so old and new pods run concurrently during rollout. Feature flags (OpenFeature + flagd or a simple DB table) decouple deploy from release for risky AI features.

## 10.5 Reliability engineering
| Failure | Designed behaviour | How it's verified |
|---|---|---|
| LLM provider unavailable | retries → circuit breaker → fallback model allowed by data policy → else graceful error | chaos test: block egress to provider |
| Embedding/model-server down | query: degrade to keyword-only search with banner; ingestion: jobs wait in queue | kill model-server pods |
| DB unavailable | readiness fails → no new traffic; requests fail fast with 503 Problem Details; workers nack & retry | restart PG / failover |
| RabbitMQ unavailable | outbox keeps events in DB; relay resumes; nothing lost | stop broker 10 min during uploads |
| Worker crash | message redelivered; stage idempotent; LangGraph resumes from checkpoint | `kubectl delete pod` mid-job |
| Parser failure | permanent error → quarantine + admin alert | malformed fixtures |
| API pod crash | K8s restarts; client SSE reconnect resumes from Redis stream | kill pod during stream |
| Bad deployment | canary analysis fails → automatic rollback | deploy a version that returns 500s |
| Redis down | sessions fall back to DB lookup; caches bypassed; rate limiting fails *closed for anonymous, open-with-local-limit for authenticated* (documented decision) | stop Redis |
| Network interruption | `client_message_id` dedupe + resume endpoint | Playwright offline toggle |

Chaos testing with **Chaos Mesh** or **Litmus** in staging; results in `docs/testing/chaos-report.md`.

## 10.6 Backups and disaster recovery
- PostgreSQL: PITR (WAL) 14 days + daily snapshots 35 days; monthly restore drill CronJob restores into a scratch instance and runs integrity checks (row counts, RLS policies present, sample queries).
- Object storage: versioning + cross-region replication for prod; lifecycle expiry for deleted documents after retention window.
- Vector data lives in PG → covered by PG backups; also reproducible via re-embedding.
- RPO 15 min, RTO 4 h targets (documented, drilled).
- Deletion & backups policy documented (deleted data ages out of backups within 35 days).

## 10.7 Dedicated-tenant isolation option
Helm values + Terraform module to deploy an isolated stack (own namespace/cluster, DB, buckets, KMS key) for regulated tenants; `tenants.isolation_mode=dedicated` routes that tenant's traffic via host-based ingress.

## 10.8 Exit gate
- [ ] `terraform apply` + Argo CD bring up staging from zero, documented in `docs/deployment/guide.md`.
- [ ] Canary rollout with automatic rollback demonstrated (recorded).
- [ ] Chaos scenarios in 10.5 executed with expected behaviour.
- [ ] Restore drill succeeds; RPO/RTO measured.
- [ ] All images signed, scanned, non-root; NetworkPolicies default-deny.
