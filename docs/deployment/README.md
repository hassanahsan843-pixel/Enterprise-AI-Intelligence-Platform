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
`restore.sh <file> <new database>` restores it beside the live one.
`python -m app.cli.backup_objects backup|verify` copies every bucket with a SHA-256 manifest
and checks it against a database. `infrastructure/scripts/drill.py` runs all of it end to end
and checks the restored copy; the last drill passed (results in `docs/testing`).

Not covered: restoring objects into a new storage server, point-in-time recovery (WAL
archiving), scheduled or off-site backups. A managed database and storage service should
provide those.

## Gaps against the plan

Nothing is deployed (by decision): the Kubernetes manifests (with egress network policies)
are only rendered and validated in CI (kubeconform), and the release workflow that builds,
scans, signs and attaches an SBOM to images has never run. No Terraform or Helm chart, no
cloud environment and no secret-manager integration.
