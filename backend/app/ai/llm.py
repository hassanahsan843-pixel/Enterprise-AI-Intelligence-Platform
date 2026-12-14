"""Language model adapters. Each streams text and then one Usage; nothing above this layer
knows which vendor is answering."""

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic
import httpx

Message = dict[str, str]  # {"role": "system" | "user" | "assistant", "content": ...}

# Claude models for which the API can re-run a declined request on another model.
_CLAUDE_FALLBACKS = ("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class LLMError(Exception):
    """The provider could not produce an answer. Safe to try another model."""


class LLMProvider(Protocol):
    def stream(
        self, messages: Sequence[Message], model: str, max_tokens: int
    ) -> AsyncIterator[str | Usage]: ...


class Ollama:
    """A model served on our own hardware."""

    def __init__(self, url: str, context_window: int = 8192) -> None:
        self.url, self.context_window = url, context_window

    async def stream(
        self, messages: Sequence[Message], model: str, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        payload = {
            "model": model,
            "messages": list(messages),
            "stream": True,
            "options": {
                "temperature": 0,
                "num_ctx": self.context_window,
                "num_predict": max_tokens,
            },
        }
        timeout = httpx.Timeout(300, connect=5)
        try:
            async with (
                httpx.AsyncClient(timeout=timeout) as client,
                client.stream("POST", f"{self.url}/api/chat", json=payload) as response,
            ):
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    event: dict[str, Any] = json.loads(line)
                    if "error" in event:
                        raise LLMError("the local model reported an error")
                    if text := event.get("message", {}).get("content"):
                        yield text
                    if event.get("done"):
                        yield Usage(event.get("prompt_eval_count", 0), event.get("eval_count", 0))
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            raise LLMError(type(exc).__name__) from exc


class OpenAICompatible:
    """OpenAI's chat completions shape, also served by vLLM, LM Studio and Azure gateways."""

    def __init__(self, url: str, api_key: str) -> None:
        self.url, self.api_key = url.rstrip("/"), api_key

    async def stream(
        self, messages: Sequence[Message], model: str, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        payload = {
            "model": model,
            "messages": list(messages),
            "max_completion_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with (
                httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5)) as client,
                client.stream(
                    "POST", f"{self.url}/chat/completions", json=payload, headers=headers
                ) as response,
            ):
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    event = json.loads(line[6:])
                    for choice in event.get("choices") or []:
                        if text := choice.get("delta", {}).get("content"):
                            yield text
                    if usage := event.get("usage"):
                        yield Usage(usage["prompt_tokens"], usage["completion_tokens"])
        except (httpx.HTTPError, json.JSONDecodeError, KeyError) as exc:
            raise LLMError(type(exc).__name__) from exc


class Claude:
    """Anthropic's Messages API. Sampling settings are not sent: current models reject them."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def stream(
        self, messages: Sequence[Message], model: str, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns: list[Any] = [m for m in messages if m["role"] != "system"]
        extra: dict[str, Any] = {}
        if model.startswith(_CLAUDE_FALLBACKS):
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            async with (
                anthropic.AsyncAnthropic(api_key=self.api_key) as client,
                client.beta.messages.stream(
                    model=model,
                    # Thinking counts against this limit, so leave it room.
                    max_tokens=max(max_tokens, 8000),
                    system=system,
                    messages=turns,
                    **extra,
                ) as stream,
            ):
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise LLMError(type(exc).__name__) from exc
        if final.stop_reason == "refusal":
            raise LLMError("the model declined the request")
        yield Usage(final.usage.input_tokens, final.usage.output_tokens)


class FakeLLM:
    """Scripted stand-in for tests. Without a script it quotes the first source."""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[list[Message]] = []
        self.models: list[str] = []  # the model asked, per call

    async def stream(
        self, messages: Sequence[Message], model: str, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        self.calls.append(list(messages))
        self.models.append(model)
        reply = self.replies.pop(0) if self.replies else self._quote(messages)
        if isinstance(reply, Exception):
            raise reply
        for start in range(0, len(reply), 7):
            yield reply[start : start + 7]
        yield Usage(len(str(messages)) // 4, len(reply) // 4)

    @staticmethod
    def _quote(messages: Sequence[Message]) -> str:
        prompt = messages[-1]["content"]
        if '<source id="S1"' not in prompt:
            return "NOT_FOUND"
        body = prompt.split('<source id="S1"', 1)[1].split(">\n", 1)[1].split("\n</source>")[0]
        return f"{body.splitlines()[-1].split('. ')[0].rstrip('.')} [S1]."
