# Advanced ML (Phase 11)

**Phase 11 is not done.** No model has been trained or fine-tuned, and the `ml/` folder is empty.

| Planned | Why not | What it needs |
|---|---|---|
| Document and intent classifiers | The corpus has 30 documents; the plan asks for 2,000 labelled ones | Labelled data, model download |
| Reranker fine-tuning | The reranker was measured and left off: no gain on this data | A harder, larger evaluation set first |
| LoRA / QLoRA | No GPU, no justified use yet | GPU, model download |
| Model routing | Only one chat model is installed | A second model and per-model evaluation |
| GraphRAG, multimodal | Need extraction, vision or speech models | Model downloads |
| Drift monitoring | No real traffic to compare against | Production use |

Done from the plan's extension list: a content health report (`GET /api/v1/admin/content-health`)
listing documents that expired or expire within 30 days. It has no screen yet. Identical files
are already refused at upload.
