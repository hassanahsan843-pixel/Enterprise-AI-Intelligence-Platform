# Observability

- **Logs**: structured JSON, one line per request, with `request_id`. No document or prompt text.
- **Metrics**: the API serves `/metrics` (HTTP counts and times, answers by outcome, answer time,
  tokens); the model server and RabbitMQ expose their own.
- **Dashboards and alerts**: `docker-compose.monitoring.yml` and `infrastructure/monitoring`.
  They have **not been run**, because the images were not downloaded.
- **Cost**: usage records per tenant and department, in the admin console.

Not done, against the plan: OpenTelemetry traces, Loki, Tempo, metrics from the workers and the
relay, SLO burn-rate alerts, and an alert delivery channel (Alertmanager has no receiver).
