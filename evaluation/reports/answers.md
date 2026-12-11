# Answer evaluation

Model: llama3.2:3b via Ollama.

| Measure | Result |
|---|---|
| questions | 79 |
| abstained when it should | 1 |
| answered when it should | 0.887 |
| answers with every expected fact | 1 |
| answers citing only expected documents | 0.927 |
| answers citing an expected document | 1 |
| unreadable documents cited | 0 |
| failed | 0 |
| median latency ms | 5979 |
| p95 latency ms | 12987 |

## Cases that did not behave as expected

- semantic-020 (abstained, insufficient_evidence): I couldn't find anything you have access to that answers this.
- semantic-021 (abstained, insufficient_evidence): I couldn't find anything you have access to that answers this.
- semantic-022 (abstained, insufficient_evidence): I couldn't find anything you have access to that answers this.
- multi_doc-033 (abstained, unsupported_answer): I couldn't confirm an answer from the documents, so I won't guess.
- multi_hop-042 (abstained, unsupported_answer): I couldn't confirm an answer from the documents, so I won't guess.
- conflicting-045 (abstained, unsupported_answer): I couldn't confirm an answer from the documents, so I won't guess.
- multilingual-083 (abstained, unsupported_answer): I couldn't confirm an answer from the documents, so I won't guess.
