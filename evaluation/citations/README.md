# Citation verifier: misleading-claim acceptance set

`build.py` writes `claims.jsonl` (and the copy the backend tests read,
`backend/tests/data/citation_claims.jsonl`): source sentences with claims about them. Each
misleading claim reuses most of its source's words, so a word-overlap check would accept
it, and changes the meaning in one way: number, unit, period, bound, date, negation,
opposite, stronger modality, quantifier or roles. Supported claims are faithful paraphrases
the verifier must not refuse.

`backend/tests/unit/test_citation_verifier.py` runs the set in CI.

## Results (2026-12-13, `app/ai/citations.py`, threshold 0.5)

| Split | Misleading claims refused | Faithful paraphrases accepted |
|---|---|---|
| dev (used to write the rules) | 106 / 106 (100%) | 29 / 29 (100%) |
| held-out (written after, never tuned on) | 32 / 33 (97%) | 10 / 12 (83%) |

The dev numbers are not a measure of quality: the rules were written until they passed.
The held-out numbers are the honest ones, and the set is small. Its misses:

- "Every intern receives a monthly stipend of 600 euros" passed against "Interns *may*
  receive…": a universal claim against a permissive source with no partial word in it.
- "Backups are deleted after being kept for 35 days" was refused: "after" is not in the
  source ("kept for 35 days and then deleted"), and temporal words must match.
- "Only senior managers can use company cars" was refused: too few shared content words
  after stemming ("use" against "available").

The verifier rejects paraphrases that change the wording a lot. That is the safe way to fail:
the sentence is left out and the answer is marked partial. It does not invent support.

## Limits

- The rules are only for English.
- There is no NLI model. Its download was not approved for this project. `entails()` is the
  single place to plug one in, behind the same `(ok, reason, score)` contract.
- These are synthetic, hand-written claims, reviewed by their author only. No second human
  has reviewed them, and they are not drawn from real model output. A human-reviewed set of
  real answers would be the next step.
