# Answer experiments

Run with `EAP_EVAL_ANSWERS=1` on `tests/integration/test_answer_eval.py`; the full report is
in `evaluation/reports/answers.md`. 79 questions (the four asked "as of" a past date are left
to the retrieval evaluation), `bge-m3` retrieval, `llama3.2:3b` on Ollama, CPU.

| Measure | Result | Exit-gate target |
|---|---|---|
| Abstained when it should | 100% | at least 95% |
| Answered when it should | 88.7% | none set |
| Answers with every expected fact | 100% | at least 95% (stands in for faithfulness) |
| Answers citing an expected document | 100% | at least 95% (stands in for citation support) |
| Answers citing only expected documents | 92.7% | none set |
| Unreadable documents cited | 0 | 0 |
| Median / p95 time | 6.0 s / 13.0 s | none set |

## Where it refuses although it could answer

- Three questions in other wording or languages fell below the evidence threshold, so no model
  was called.
- Four answers were dropped by verification: the model's sentences did not share enough words
  with their sources, which happens with comparisons and with answers in another language.

## How much to trust this

The checks are mechanical and the data is the same small synthetic set used to tune retrieval.
"Every expected fact appears" does not show that nothing else in the answer is wrong, and no
person or judge model has rated the answers.
