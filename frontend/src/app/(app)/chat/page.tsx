"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { Bubble, messageSchema } from "@/components/chat/message";
import { apiFetch } from "@/lib/api";
import { streamAnswer } from "@/lib/chat-stream";

const conversationSchema = z.object({ id: z.string(), title: z.string() });
const conversationsSchema = z.object({ items: z.array(conversationSchema) });
const messagesSchema = z.object({ items: z.array(messageSchema) });

type Live = { question: string; text: string; stage: string; messageId?: string };

const STAGES: Record<string, string> = {
  retrieving: "Searching your documents…",
  generating: "Writing the answer…",
};

export default function Page() {
  const client = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [live, setLive] = useState<Live | null>(null);
  const [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null);

  const conversations = useQuery({
    queryKey: ["conversations"],
    queryFn: () => apiFetch("/api/v1/chat/conversations", conversationsSchema),
  });
  const messages = useQuery({
    queryKey: ["messages", selected],
    queryFn: () =>
      apiFetch(`/api/v1/chat/conversations/${selected}/messages?limit=100`, messagesSchema),
    enabled: selected !== null,
  });

  useEffect(() => () => abort.current?.abort(), []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const question = input.trim();
    if (!question || live) return;
    setError("");
    setLive({ question, text: "", stage: "retrieving" });
    const controller = new AbortController();
    abort.current = controller;
    try {
      let id = selected;
      if (!id) {
        const created = await apiFetch("/api/v1/chat/conversations", conversationSchema, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
        id = created.id;
        setSelected(id);
      }
      setInput("");
      await streamAnswer(id, question, controller.signal, (name, data) => {
        setLive((current) => {
          if (!current) return current;
          if (name === "answer_start") return { ...current, messageId: String(data.message_id) };
          if (name === "status") return { ...current, stage: String(data.stage) };
          if (name === "answer_delta") return { ...current, text: current.text + data.text };
          return current;
        });
        if (name === "error") setError(String(data.message));
      });
      await client.invalidateQueries({ queryKey: ["messages", id] });
      await client.invalidateQueries({ queryKey: ["conversations"] });
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : "Something went wrong");
        setInput(question);
      }
    } finally {
      setLive(null);
    }
  }

  async function change(id: string, init: RequestInit) {
    await apiFetch(`/api/v1/chat/conversations/${id}`, z.unknown(), {
      headers: { "Content-Type": "application/json" },
      ...init,
    });
    await client.invalidateQueries({ queryKey: ["conversations"] });
  }

  function rename(id: string) {
    const title = window.prompt("New name")?.trim();
    if (title) void change(id, { method: "PATCH", body: JSON.stringify({ title }) });
  }

  function remove(id: string) {
    if (!window.confirm("Delete this conversation?")) return;
    setSelected(null);
    void change(id, { method: "DELETE" });
  }

  async function stop() {
    if (!live?.messageId) return;
    await apiFetch(`/api/v1/chat/messages/${live.messageId}/cancel`, z.unknown(), {
      method: "POST",
    });
  }

  // While an answer streams, the saved copies of this question and answer are not shown twice.
  const saved = messages.data?.items ?? [];
  const shown = live
    ? saved.filter((m) => m.id !== live.messageId && m.status !== "streaming")
    : saved;

  return (
    <section className="flex max-w-5xl flex-col gap-6 md:flex-row">
      <aside className="shrink-0 space-y-2 text-sm md:w-56">
        <button
          onClick={() => setSelected(null)}
          disabled={live !== null}
          className="w-full rounded-md border border-border px-3 py-2 text-left"
        >
          New conversation
        </button>
        <ul className="space-y-1">
          {conversations.data?.items.map((conversation) => (
            <li key={conversation.id}>
              <button
                onClick={() => setSelected(conversation.id)}
                disabled={live !== null}
                aria-current={conversation.id === selected}
                className="w-full truncate rounded-md px-3 py-1 text-left aria-[current=true]:bg-border"
              >
                {conversation.title}
              </button>
            </li>
          ))}
        </ul>
        {selected && !live && (
          <p className="flex gap-3 text-xs">
            <button type="button" onClick={() => rename(selected)} className="underline">
              Rename
            </button>
            <button type="button" onClick={() => remove(selected)} className="underline">
              Delete
            </button>
          </p>
        )}
      </aside>

      <div className="min-w-0 flex-1 space-y-4">
        <h1 className="text-xl font-semibold">Chat</h1>
        <div className="space-y-4 text-sm">
          {selected && shown.map((message) => <Bubble key={message.id} message={message} />)}
          {live && (
            <>
              <p className="ml-12 rounded-md bg-border px-3 py-2">{live.question}</p>
              <p className="px-1 whitespace-pre-wrap" aria-live="polite">
                {live.text || <span className="text-muted">{STAGES[live.stage]}</span>}
              </p>
            </>
          )}
          {error && <p className="text-red-600">{error}</p>}
        </div>

        <form onSubmit={submit} className="flex gap-3">
          <input
            aria-label="Your question"
            value={input}
            maxLength={4000}
            onChange={(event) => setInput(event.target.value)}
            placeholder="Ask about your documents"
            className="flex-1 rounded-md border border-border bg-transparent px-3 py-2"
          />
          {live ? (
            <button type="button" onClick={stop} className="rounded-md border border-border px-4">
              Stop
            </button>
          ) : (
            <button className="rounded-md border border-border bg-border px-4 py-2">Send</button>
          )}
        </form>
        <p className="text-xs text-muted">
          Answers use only documents you can read. Check the cited passage before relying on one.
        </p>
      </div>
    </section>
  );
}
