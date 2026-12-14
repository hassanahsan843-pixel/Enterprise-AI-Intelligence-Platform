# Advanced ML (Phase 11)

**Phase 11 is partly done.** No large model was trained or fine-tuned (no GPU, and no paid
service or new model download was allowed). Two pieces run without either.

## Document type classifier (`backend/app/ml/doctype.py`)

A one-hidden-layer network over hashed word and word-pair features (4,096 buckets, 16 hidden
units, ReLU, softmax), with **backpropagation written out by hand** in plain Python: no
numerical library is installed in the backend. `tests/unit/test_doctype.py` checks every
gradient against finite differences, with and without L2.

- Data: `ml/training/doctype/generate.py` writes 2,560 synthetic company documents of 8 types
  in three writing styles, with stray sentences of other types, shared boilerplate, random
  names and numbers, and mostly uninformative titles ("Scan 0042").
- Training: `ml/training/doctype/train.py`, plain SGD, rate halved when validation stops
  improving, best epoch kept. 5 s on one CPU core. Report: `ml/experiments/doctype.json`.
- Use: ingestion keeps the title rules first and asks the model only when the title says
  nothing; the model's answer is used only at probability ≥ 0.7.

| Test set (480 documents each) | Title rules | Model (always answers) | As deployed (rules, then model ≥ 0.7) |
|---|---|---|---|
| New documents, known writing styles | accuracy 0.11 | 1.00 | 1.00 coverage, **0 wrong** |
| A writing style never seen in training | 0.14 | 0.37 | 0.18 coverage, **0 wrong** |

What this shows: the method works and the confidence gate keeps it from guessing wrong, even
on an unfamiliar style. What it does not show: accuracy on a real company's documents. The
data is synthetic and written by the developer; in-style accuracy of 1.00 means the templates
are easy, and the unseen-style score (0.37 ungated) shows a bag-of-words model does not
generalise to new phrasing. Real use needs labelled real documents.

## Model routing (`backend/app/ai/routing.py`)

A chat model can carry `params.tier` = `fast` or `strong` in the model registry. Before
generation, each question gets difficulty points from cheap signals (length, words asking for
comparison or reasoning, several questions, numbers to work with, sources from three or more
documents); at 3 points it goes to the strong tier, otherwise the fast one. Routing only
reorders the usable models, so a failing model still falls through to the next and an
untiered installation behaves exactly as before. Tested in `tests/unit/test_routing.py` and
`test_chat.py::test_hard_questions_go_to_the_strong_model`.

Not measured: whether it improves answers. Only one chat model (`llama3.2:3b`) is installed
and a second was not downloaded, so there is nothing to compare.

## Still not done

| Planned | Why not | What it needs |
|---|---|---|
| Intent classifier | No real queries to label | Production traffic |
| Reranker fine-tuning | The off-the-shelf reranker lifts MRR 0.985 → 0.996 on the large set but costs 15× latency on CPU (`docs/experiments/retrieval.md`); fine-tuning not attempted | A GPU, labelled pairs |
| LoRA / QLoRA | No GPU, no justified use yet | GPU, model download |
| GraphRAG, multimodal | Need extraction, vision or speech models | Model downloads |
| Drift monitoring | No real traffic to compare against | Production use |

Done from the plan's extension list: a content health report (`GET /api/v1/admin/content-health`)
listing documents that expired or expire within 30 days. It has no screen yet. Identical files
are already refused at upload.
