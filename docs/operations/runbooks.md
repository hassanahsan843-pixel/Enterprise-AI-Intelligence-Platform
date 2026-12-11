# Runbooks

Metrics and alerts: `infrastructure/monitoring`. Logs are JSON on stdout and carry
`request_id`; a user can quote that id from any error.

## api-down
`docker compose ps`, then `docker compose logs --tail 200 backend-api`. `GET /readyz` names the
failing dependency (PostgreSQL, Redis, RabbitMQ or storage). Restart only after reading the log.

## high-error-rate
Filter logs for `unhandled_error`. If it started with a release, roll back (see
`docs/deployment`).

## answers-failing
Search logs for `answer_failed`. Usual cause: the model service is unreachable (Ollama stopped,
or an external provider's key or quota). The circuit breaker retries by itself once it is back.

## slow-answers
Compare with token rate and model-server latency. A local model on CPU slows with concurrent
users; reduce load or use a faster model (admin console, Models).

## dead-letters
Open the RabbitMQ UI, read the dead message's error, fix the cause, then retry the document from
the pipelines page. Do not purge the queue before reading it.

## queue-backlog
Check that `worker-ingestion` and `worker-default` are up; add worker replicas.

## refused-requests
Look at the audit log for refused actions. Many from one account suggests probing: disable the
user and revoke their sessions.
