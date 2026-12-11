# Answer generation

Code: `app/ai/{llm,guardrails,citations}.py`, `app/services/{chat,models}.py`.

## Path of one question

1. **Record.** The question is cleaned of control characters and stored with a placeholder
   answer. Sending the same `client_message_id` again returns the same answer. The monthly
   token quota and a per-user rate limit are checked first.
2. **Rewrite.** Short or referential follow-ups are made to stand alone using only the user's
   earlier *questions*, never earlier answers, which may quote text the user can no longer read.
3. **Retrieve** with the permission filters (see [retrieval.md](retrieval.md)).
4. **Clean sources.** Sentences that try to instruct a model are removed and audited.
5. **Check evidence.** With too little evidence the answer abstains without calling a model.
6. **Choose a model.** Content that is classified 3 or higher, carries a PII finding that
   blocks external processing, or belongs to a tenant with `external_llm` off goes only to a
   local model. A failing provider is skipped; five failures pause it for 30 seconds.
7. **Verify.** Output is held back one sentence at a time. A sentence is released only if the
   cited passage (or another retrieved one) contains all its numbers and enough of its words.
   Text repeating the system prompt, HTML and URLs absent from the sources are removed.
8. **Persist** the answer, citations, retrieval stages, usage and an audit entry without
   content. Access to every cited document is checked again at this point.

Reading an old answer checks access again: if any cited document is no longer readable, the
whole answer is hidden.

## Streaming

Generation runs in a background task that writes events to a Redis stream kept for one hour.
`POST /chat/stream` and `GET /chat/messages/{id}/events` read that stream, so reconnecting
never generates twice. Events are listed in [the API contract](../api/contract.md).

## Models and prompts

Models live in `model_registry`; the platform seeds `llama3.2:3b` on Ollama. An administrator
adds a tenant model and marks it default with `POST /admin/models`; no code changes. OpenAI-
compatible and Claude providers are used only when `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` is
set. The Claude adapter asks the API to fall back to another Claude model on a refusal. The
answer prompt is `rag.answer` in `prompt_versions`.

## Limits

- Verification is word and number overlap, not an entailment model. It can pass a sentence
  that reverses the meaning of its source ("may" versus "may not") and can drop a faithful
  paraphrase that uses different words, notably when the answer is in another language than
  the source.
- Because unverified sentences are dropped, an answer can be incomplete; it is then marked
  `partial`.
- The generating task lives in the API process. If that process stops, the answer is marked
  failed and the user can ask again.
- Not built yet: summarisation, export, translation, prompt administration, workspaces,
  attachments, sharing, bookmarks and saved prompts.
