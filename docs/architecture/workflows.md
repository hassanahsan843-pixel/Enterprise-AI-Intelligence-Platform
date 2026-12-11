# Workflows

Code: `app/ai/workflows.py` (pure logic), `app/services/{workflows,analytics}.py`.

A request creates a `workflow_runs` row and an outbox event; `worker-default` runs it with the
starter's current permissions. Results quote documents verbatim, so no language model is
involved and nothing can be invented. A result is hidden, and cannot be exported, once any of
its sources is unreadable.

| Type | What it does |
|---|---|
| `compare` | Differences between two documents, section by section (heading match + text diff) |
| `summarize` | The opening sentence of every section |
| `contradiction_check` | Similar sentences with different numbers (a heuristic) |
| `analytics` | Totals from `business_records` through fixed query templates |
| `report` | Up to five of the above; export as DOCX, XLSX or Markdown |

A report marked `external` waits until someone else with `workflows.approve` approves it.

## Differences from the plan

- No LangGraph, planner or model-written steps: workflows are short deterministic functions.
  A crashed run is retried from the start, which is safe because they only read.
- No text-to-SQL: analytics are templates, so there is no SQL to attack or validate.
- No PDF export, charts or semantic (meaning-level) comparison, and no 30-case workflow
  evaluation set. Heading renames show as one removed and one added section.
