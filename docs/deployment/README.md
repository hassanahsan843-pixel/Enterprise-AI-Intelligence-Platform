# Deployment

`infrastructure/kubernetes` holds Kustomize manifests for the application: API, workers, relay,
model server and web, with a migration job, network policies and autoscaling.

**Status: they render (`kubectl kustomize`) but have never been applied to a cluster.**

## What you must provide

PostgreSQL 16 with pgvector (managed), Redis, RabbitMQ, S3-compatible storage, ClamAV, a
language model endpoint, an ingress controller with a TLS certificate, a secret manager and an
image registry. The manifests deliberately do not run databases in the cluster.

## Order

1. Build and push the three images (`runtime` targets) with a version tag.
2. Create the database roles once with `python -m app.db.bootstrap` and a superuser URL.
3. Create `backend-secrets` and `migration-secrets` (`secrets.example.env`).
4. Edit hostnames in `base/config.yaml` and `base/ingress.yaml`, and the registry and tag in
   `overlays/production`.
5. `kubectl apply -k infrastructure/kubernetes/overlays/production`. A finished migration job
   must be deleted before the next release can run it again.

Roll back with `kubectl rollout undo deployment/<name>`. Migrations are forward-only in
production, so a release must stay compatible with the previous schema.

## Backup and restore

`infrastructure/scripts/backup.sh <file>` dumps the compose database;
`restore.sh <file> <new database>` restores it beside the live one. Tried on 2026-12-11: row
counts of users, documents, chunks, audit logs and the number of security policies matched.

Not covered: object storage (uploaded originals) needs its own replication or backup; a managed
database should use point-in-time recovery; no scheduled backups or restore drill exist.

## Gaps against the plan

No Terraform or Helm chart, no cloud environment, no image build, scan, signing or deploy steps
in CI, no egress network policies and no secret-manager integration.
