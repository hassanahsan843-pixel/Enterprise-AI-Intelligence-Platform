# Limitations

What this project does not do, and what it cannot claim.

## Not production-proven
- It has only run on one development machine. Kubernetes manifests were never applied; the
  Prometheus and Grafana configuration was never run.
- Load, soak, chaos and backup drills ran on one development machine (see `docs/testing`):
  they show behaviour and relative capacity, not what production hardware would do. One API
  process handles about 14 requests/s on this machine; answers are limited by one local model
  on CPU.
- No external penetration test or manual accessibility audit. Automated checks (ZAP
  baseline, axe in the browser tests, fuzzing, security tests) are written or configured by
  the same developer as the code.
- Animations and the light theme were checked by eye in one browser (Chromium), not on real
  devices or in Safari/Firefox.

## Answer quality
- Evaluation uses 83 hand-written questions over 30 short documents and a generated set of
  1,000 questions over 500 documents, all by the developer. Real documents are longer and
  messier; expect worse numbers.
- Sentence verification is a rule-based entailment check (numbers, bounds, negation,
  modality, opposites, roles), not a model that understands meaning: it refused 97% of
  misleading held-out claims and accepted 83% of faithful paraphrases. A citation shows where
  to check; it does not prove the claim.
- The local model (`llama3.2:3b`) on this machine took about 6 s per answer (p95 13 s).
- Contradiction detection only finds similar sentences with different numbers.

## Missing features, against the plan
| Area | Missing |
|---|---|
| Web | Tenant and answer-inspector pages; PDF rendering in the viewer; translations; conversation full-text search |
| API | Cloud connectors (SharePoint, Drive, OneDrive) need credentials and network: they refuse to sync |
| Platform | API keys, WebAuthn, SCIM, platform-admin work inside another tenant |
| Workflows | Charts, planner or model-written steps |
| Operations | Tracing backend, log aggregation, alert delivery (no observability stack was installed), Terraform, canary releases |
| Phase 11 | Fine-tuning, LoRA, intent classifier, GraphRAG, multimodal (see `docs/ml`) |

## Exit gates not met
Phase 6 (Lighthouse, axe, time to first token), Phase 7 (30-case workflow evaluation, DOCX/PDF
comparison set, 20 golden analytics queries), Phase 8 (full gate set, load and security
reports), Phases 9–11 (nothing deployed or trained), Phase 12 (recorded demo, staging).
