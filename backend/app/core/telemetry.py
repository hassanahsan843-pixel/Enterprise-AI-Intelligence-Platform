"""Product metrics, exposed on /metrics next to the HTTP ones. Counts and times only."""

from prometheus_client import Counter, Histogram

ANSWERS = Counter("eap_answers_total", "Finished chat answers", ["status"])
ANSWER_SECONDS = Histogram(
    "eap_answer_duration_seconds",
    "Question to finished answer",
    buckets=(0.5, 1, 2, 4, 8, 15, 30, 60, 120),
)
LLM_TOKENS = Counter("eap_llm_tokens_total", "Tokens used", ["model", "direction"])
