# Limitations

What this project does not do, and what it cannot claim.

## Not production-proven
- It has only run on one development machine. Kubernetes manifests were never applied; the
  Prometheus and Grafana configuration was never run.
- No capacity, stress, soak or chaos testing. The load test used an empty tenant.
- No external penetration test, security scan or accessibility audit. The fuzzer and the
  security tests are written by the same developer as the code.
- The interface is dark only (no light theme), and its animations were checked by eye in one
  browser (Chromium) at desktop and phone sizes, not on real devices or in Safari/Firefox.

## Answer quality
- Evaluation uses 83 questions over 30 short documents written by the developer. Real documents
  are longer and messier; expect worse numbers.
- Sentence verification checks word and number overlap, not meaning. A citation shows where to
  check, it does not prove the claim.
- The local model (`llama3.2:3b`) on this machine took about 6 s per answer (p95 13 s).
- Contradiction detection only finds similar sentences with different numbers.

## Missing features, against the plan
| Area | Missing |
|---|---|
| Web | Prompt, evaluation, connector, tenant and answer-inspector pages; Markdown and PDF rendering; translations; theme switch; conversation search, pin and archive; MFA management |
| API | Prompts, evaluations, connectors, workspaces, saved prompts, bookmarks, chat exports and sharing still answer 501 |
| Platform | API keys, WebAuthn, SCIM, platform-admin work inside another tenant, Content-Security-Policy |
| Workflows | PDF export, charts, planner or model-written steps |
| Operations | Tracing, log aggregation, worker metrics, alert delivery, Terraform, image pipeline, canary releases |
| Phase 11 | All model training and the intelligence extensions (see `docs/ml`) |

## Exit gates not met
Phase 6 (Lighthouse, axe, time to first token), Phase 7 (30-case workflow evaluation, DOCX/PDF
comparison set, 20 golden analytics queries), Phase 8 (full gate set, load and security
reports), Phases 9–11 (nothing deployed or trained), Phase 12 (recorded demo, staging).
