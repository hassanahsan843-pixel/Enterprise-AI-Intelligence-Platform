import { afterEach, expect, test, vi } from "vitest";

import { streamAnswer } from "./chat-stream";

afterEach(() => vi.unstubAllGlobals());

const event = (id: string, name: string, data: object) =>
  `id: ${id}\nevent: ${name}\ndata: ${JSON.stringify(data)}\n\n`;

function stream(chunks: string[], fail = false): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      pull(controller) {
        const chunk = chunks.shift();
        if (chunk !== undefined) controller.enqueue(encoder.encode(chunk));
        else if (fail) controller.error(new TypeError("network lost"));
        else controller.close();
      },
    }),
  );
}

test("events split across chunks are put back together", async () => {
  const text = event("1-0", "answer_delta", { text: "Hi" }) + event("2-0", "answer_complete", {});
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(stream([": keep-alive\n\n", text.slice(0, 20), text.slice(20)])));
  const seen: string[] = [];
  await streamAnswer("c", "q", new AbortController().signal, (name) => seen.push(name));
  expect(seen).toEqual(["answer_delta", "answer_complete"]);
});

test("a dropped connection resumes after the last event without asking again", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(stream([event("1-0", "answer_start", { message_id: "m" })], true))
    .mockResolvedValueOnce(stream([event("2-0", "answer_complete", {})]));
  vi.stubGlobal("fetch", fetch);
  const seen: string[] = [];
  await streamAnswer("c", "q", new AbortController().signal, (name) => seen.push(name));
  expect(seen).toEqual(["answer_start", "answer_complete"]);
  expect(fetch.mock.calls[1][0]).toBe("/backend/api/v1/chat/messages/m/events?last_event_id=1-0");
});

test("a refused question reports the server's reason", async () => {
  const refused = new Response(JSON.stringify({ detail: "Too many requests" }), { status: 429 });
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(refused));
  await expect(
    streamAnswer("c", "q", new AbortController().signal, () => undefined),
  ).rejects.toThrow("Too many requests");
});
