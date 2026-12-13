import { afterEach, expect, test, vi } from "vitest";
import { z } from "zod";

import { ApiError, apiFetch } from "./api";
import { parseEvent, streamAnswer } from "./chat-stream";

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "eap_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

// --- server-sent events ----------------------------------------------------------------

test("event blocks follow the EventSource rules", () => {
  expect(parseEvent('event: a\ndata: {"x":1}')).toEqual({ name: "a", data: { x: 1 }, id: undefined });
  expect(parseEvent('id: 7-0\nevent:a\ndata:{"x":1}')).toEqual({ name: "a", data: { x: 1 }, id: "7-0" });
  expect(parseEvent('event: a\ndata: {"text":\ndata: "two lines"}')?.data).toEqual({ text: "two lines" });
  expect(parseEvent("event: a")?.data).toEqual({});
  expect(parseEvent('data: {"text": "a: b"}\nevent: a')?.data).toEqual({ text: "a: b" });
});

test("comments, nameless and unreadable events are skipped", () => {
  expect(parseEvent(": keep-alive")).toBeNull();
  expect(parseEvent('data: {"x":1}')).toBeNull();
  expect(parseEvent("event: a\ndata: {broken")).toBeNull();
  expect(parseEvent("event: a\ndata: [1,2]")).toBeNull();
  expect(parseEvent("event: a\ndata: null")).toBeNull();
  expect(parseEvent("")).toBeNull();
});

function stream(chunks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      pull(controller) {
        const chunk = chunks.shift();
        if (chunk === undefined) controller.close();
        else controller.enqueue(encoder.encode(chunk));
      },
    }),
  );
}

test("CRLF streams and a broken event in the middle do not stop the answer", async () => {
  const body = [
    'event: answer_delta\r\ndata: {"text":"Hi"}\r\n\r\n',
    "event: answer_delta\r\ndata: {oops\r\n\r\n",
    'event: answer_delta\r\ndata: {"text":" there"}\r\n\r\nevent: answer_complete\r\ndata: {}\r\n\r\n',
  ];
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(stream(body)));
  const seen: string[] = [];
  await streamAnswer("c", "q", new AbortController().signal, (name, data) =>
    seen.push(`${name}:${String(data.text ?? "")}`),
  );
  expect(seen).toEqual(["answer_delta:Hi", "answer_delta: there", "answer_complete:"]);
});

test("a multi-byte character split across chunks arrives whole", async () => {
  const text = 'event: answer_delta\ndata: {"text":"Ünïcødé 😀"}\n\n';
  const bytes = new TextEncoder().encode(text);
  const cut = bytes.indexOf(0xf0) + 2; // inside the emoji
  const response = new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(bytes.slice(0, cut));
        controller.enqueue(bytes.slice(cut));
        controller.close();
      },
    }),
  );
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response));
  const texts: unknown[] = [];
  await streamAnswer("c", "q", new AbortController().signal, (_, data) => texts.push(data.text));
  expect(texts).toEqual(["Ünïcødé 😀"]);
});

test("the question is sent with the CSRF token and a fresh client id", async () => {
  document.cookie = "eap_csrf=tok-123";
  const fetch = vi.fn().mockResolvedValue(stream([]));
  vi.stubGlobal("fetch", fetch);
  await streamAnswer("conv", "What is our leave policy?", new AbortController().signal, () => undefined);
  await streamAnswer("conv", "again", new AbortController().signal, () => undefined);
  const [url, init] = fetch.mock.calls[0] as [string, RequestInit];
  expect(url).toBe("/backend/api/v1/chat/stream");
  expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok-123");
  const first = JSON.parse(String(init.body)) as Record<string, string>;
  const second = JSON.parse(String((fetch.mock.calls[1][1] as RequestInit).body)) as Record<string, string>;
  expect(first).toMatchObject({ conversation_id: "conv", content: "What is our leave policy?" });
  expect(first.client_message_id).not.toBe(second.client_message_id);
});

test("a stopped answer does not reconnect", async () => {
  const controller = new AbortController();
  const fetch = vi.fn().mockImplementation(() => {
    controller.abort();
    return Promise.reject(new DOMException("aborted", "AbortError"));
  });
  vi.stubGlobal("fetch", fetch);
  await expect(streamAnswer("c", "q", controller.signal, () => undefined)).rejects.toThrow();
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("a server error without a JSON body still gives a readable message", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html>", { status: 502, statusText: "Bad Gateway" })));
  const failure = streamAnswer("c", "q", new AbortController().signal, () => undefined);
  await expect(failure).rejects.toBeInstanceOf(ApiError);
  await expect(failure).rejects.toThrow("Bad Gateway");
});

// --- apiFetch ----------------------------------------------------------------------------

const json = (body: unknown, init: ResponseInit = {}) =>
  new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" }, ...init });

test("reads never send the CSRF token; writes always do", async () => {
  document.cookie = "eap_csrf=abc";
  const fetch = vi.fn().mockImplementation(() => Promise.resolve(json({ ok: true })));
  vi.stubGlobal("fetch", fetch);
  const schema = z.object({ ok: z.boolean() });
  await apiFetch("/api/v1/x", schema);
  await apiFetch("/api/v1/x", schema, { method: "post" });
  await apiFetch("/api/v1/x", schema, { method: "DELETE" });
  const sent = fetch.mock.calls.map(([, init]) => (init as RequestInit).headers as Headers);
  expect(sent[0].has("X-CSRF-Token")).toBe(false);
  expect(sent[1].get("X-CSRF-Token")).toBe("abc");
  expect(sent[2].get("X-CSRF-Token")).toBe("abc");
  expect(fetch.mock.calls[0][0]).toBe("/backend/api/v1/x");
  expect((fetch.mock.calls[0][1] as RequestInit).credentials).toBe("include");
});

test("problem details become an ApiError with the request id", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      json({ title: "Not Found", status: 404, detail: "Document not found" }, { status: 404, headers: { "X-Request-ID": "rid-1" } }),
    ),
  );
  const failure = apiFetch("/api/v1/documents/x", z.unknown());
  await expect(failure).rejects.toMatchObject({ message: "Document not found", status: 404, requestId: "rid-1" });
});

test("a problem without detail uses its title; anything else uses the status text", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ title: "Forbidden", status: 403 }, { status: 403 })));
  await expect(apiFetch("/x", z.unknown())).rejects.toThrow("Forbidden");
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("oops", { status: 500, statusText: "Server Error" })));
  await expect(apiFetch("/x", z.unknown())).rejects.toThrow("Server Error");
});

test("a response that does not match the schema is refused", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ email: 42 })));
  await expect(apiFetch("/x", z.object({ email: z.string() }))).rejects.toThrow();
});

test("an empty success body is accepted when the schema allows it", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
  await expect(apiFetch("/x", z.null(), { method: "DELETE" })).resolves.toBeNull();
});
