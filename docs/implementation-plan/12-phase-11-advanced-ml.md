# Phase 11 — Advanced ML and Intelligence Extensions (≈3–6 weeks)

**Goal:** add capabilities that are justified by measured need, each with an evaluation showing improvement over the V1 baseline. Lives in `ml/` (training) and is deployed through the model registry like any other model.

## 11.1 ML engineering foundation (`ml/`)
- Experiment tracking: **MLflow** (tracking server + model registry, artifacts in MinIO/S3) — added to compose profile `ml`.
- Dataset versioning: DVC (remote = S3/MinIO) or MLflow datasets; every dataset has a data card (source, labelling procedure, splits, class balance, PII handling).
- Reproducibility: seeded runs, pinned environments, config files (Hydra or YAML) committed; GPU optional — all trainings below fit on a single consumer GPU or Colab; small variants train on CPU.
- Promotion path: MLflow model → export (ONNX or HF format) → model-server loads by registry entry → `model_registry` row `status=candidate` → offline eval → shadow/A-B → `active`.

## 11.2 Document classifier (supervised fine-tuning — forward + backprop in practice)
Purpose: predict `document_type` and `department` during ingestion (replaces LLM zero-shot; cheaper, faster, private).
- Data: corpus documents + admin-corrected labels (every admin edit of type/department in the UI is logged as a label) → target ≥ 2,000 labelled docs (augment with synthetic docs, keep test set real).
- Model: `xlm-roberta-base` or `deberta-v3-small` with classification head; input = title + first 512 tokens + section headings.
- Training loop (`ml/training/doc_classifier/train.py`, PyTorch + HF `Trainer` or explicit loop to show understanding):
  ```
  for batch in loader:
      logits = model(**batch.inputs).logits          # forward propagation
      loss = cross_entropy(logits, batch.labels, weight=class_weights)   # L = -Σ y log ŷ
      loss.backward()                                 # backpropagation: ∂L/∂W via chain rule
      clip_grad_norm_(model.parameters(), 1.0)
      optimizer.step(); scheduler.step(); optimizer.zero_grad()   # AdamW: W ← W − η·update
  ```
  AdamW lr 2e-5, warmup 10%, 3–5 epochs, early stopping on validation macro-F1, mixed precision.
- Metrics: macro-F1, per-class precision/recall, confusion matrix, calibration (ECE); confidence threshold → below threshold falls back to LLM + flags for human review.
- Write-up `docs/ml/doc-classifier.md` explaining forward pass, loss, gradients, optimizer, results.

## 11.3 Intent classifier
- Labels = Phase 4 intents. Data: logged rewritten queries + LLM-assigned intents (silver labels) + 500 human-verified (gold test set).
- Model: small encoder (`MiniLM`/`deberta-v3-xsmall`) fine-tuned, or SetFit for few-shot.
- Deploy behind `IntentProvider`; LLM fallback when confidence < τ. Measure: accuracy, latency saved, cost saved vs LLM intent.

## 11.4 Reranker fine-tuning
- Data: (query, positive chunk, hard negatives) from golden relevance labels + clicked/cited chunks with positive feedback + hard negatives mined from top-50 non-relevant candidates.
- Model: fine-tune `bge-reranker-v2-m3` (or `ms-marco-MiniLM-L-6-v2` for speed) with `sentence-transformers` CrossEncoder; loss: binary cross-entropy or listwise (`LambdaLoss`/MultipleNegativesRanking for bi-encoder variant).
- Strict split by **document** (no leakage between train/test).
- Success criterion: nDCG@10 and Recall@5 improvement on held-out golden set without latency regression > 20%.
- Optionally fine-tune the embedding model (bi-encoder, MNRL loss) → requires full re-embedding through the migration process in Phase 3.

## 11.5 LoRA / QLoRA fine-tuning of a small open-weight LLM (optional, advanced)
- Use case where it is justified: consistent output format/tone for report sections or domain terminology on a **private** model for `private_only` data — not for injecting knowledge (that is RAG's job).
- Stack: HF `transformers` + `peft` + `trl` SFTTrainer, 4-bit QLoRA (`bitsandbytes`) on a 3–8B instruct model; served by vLLM/Ollama with the adapter.
- Eval on the same golden suite vs base model + RAG; document trade-offs (cost, quality, maintenance).

## 11.6 Intelligent model routing
- `routing_rules` + learned router: features = intent, query length, retrieved-evidence count, max rerank score, data policy, user tier; target = cheapest model whose eval-measured quality on that segment ≥ threshold.
- Start rule-based (chitchat/rewrite/intent → small model; compare/report → large model; private_only → local), then train a logistic-regression/GBM router on eval results across models.
- Report: cost per answer reduced by X% at ≤ 1-point faithfulness drop (A/B in staging).
- **Model A/B testing**: registry supports traffic split per tenant (`experiment_id`, sticky by user hash); metrics compared in Grafana + offline eval.

## 11.7 GraphRAG / knowledge graph
- Extraction stage (new ingestion stage `graph_extract`, flag-gated): spaCy NER + LLM structured extraction of `(entity, type)` and `(subject, relation, object, evidence_chunk_id)`; entity resolution via normalized names + embedding similarity.
- Storage: PostgreSQL tables `entities`, `entity_mentions`, `entity_relations` (+ `pgRouting`/recursive CTEs), or Apache AGE extension; Neo4j only if graph queries become complex (ADR).
- Retrieval: for multi-hop/relationship intents, entity-link the query → expand 1–2 hops (ACL-filtered on evidence chunks) → add evidence chunks to the candidate pool → normal rerank. Optional community summaries (Leiden clustering) for global "what are the themes" questions.
- UI: knowledge-graph visualization page (Cytoscape.js) showing entities, relations and source evidence (only authorized).
- Eval: multi-hop category Recall@5 before/after.

## 11.8 Multimodal RAG
- Images & scanned docs: OCR + vision-LLM captions/descriptions for figures and diagrams ("Explain this architecture diagram") stored as `chunk_type=image_caption` with page image reference; table extraction from images.
- Chat attachments: user uploads an image/PDF → private ephemeral ingestion → answer with citations into the attachment.
- Audio/video: faster-whisper transcription with timestamps (`chunk_type=transcript`, citations link to timestamps), ffmpeg keyframes every N seconds + captions; speaker diarization optional (`pyannote`).
- Voice input: server-side Whisper endpoint (streaming) replacing browser Web Speech API.
- Cross-modal retrieval option: CLIP/SigLIP image embeddings table for "find the slide with the org chart".

## 11.9 Drift and quality monitoring
- Query drift: embed daily query sample → compare centroid / MMD against baseline; topic clusters (BERTopic) to find new uncovered topics.
- Corpus drift: new document types, language mix shifts.
- Answer-quality drift: online LLM-judge sampling (1–5% of answers, content processed under the same data policy), abstention and feedback trends.
- Embedding-model / provider version change detection (provider model string changes).
- Triggers: alert + automatic full eval run.

## 11.10 Other extensions (pick by value)
Federated search (query connectors live without copying data, with source ACL passthrough) · semantic duplicate detection across corpus · automated document quality scoring · knowledge freshness audits (expiring/expired policies, stale docs report to owners) · personalized workspaces with recommended documents · offline/air-gapped deployment profile (all-local models).

## 11.11 Exit gate
- [ ] Each adopted extension has an experiment write-up with baseline vs new metrics and a decision.
- [ ] At least: fine-tuned document classifier (with training write-up), one routing improvement with measured cost saving, one of GraphRAG or multimodal shipped behind a flag.
- [ ] All trained models registered with dataset version, hyperparameters, metrics and model card.
