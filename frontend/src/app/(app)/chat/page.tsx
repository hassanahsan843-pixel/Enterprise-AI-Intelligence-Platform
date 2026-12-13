"use client";

import { AnimatePresence, motion } from "motion/react";
import {
  ArrowUp,
  FileSearch,
  MessageSquarePlus,
  MessageSquareText,
  Pencil,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { Avatar, Bubble, messageSchema } from "@/components/chat/message";
import { BlurText, TypingDots, ease } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";
import { streamAnswer } from "@/lib/chat-stream";
import { LiquidButton } from "@/components/ui/liquid";

const conversationSchema = z.object({ id: z.string(), title: z.string() });
const conversationsSchema = z.object({ items: z.array(conversationSchema) });
const messagesSchema = z.object({ items: z.array(messageSchema) });

type Live = { question: string; text: string; stage: string; messageId?: string };

const STAGES: Record<string, string> = {
  retrieving: "Searching your documents…",
  generating: "Writing the answer…",
};

const SUGGESTIONS = [
  { icon: FileSearch, text: "How many days of annual leave do I get?" },
  { icon: ShieldCheck, text: "What should I do after a security incident?" },
  { icon: Sparkles, text: "Summarize the travel expense policy" },
];

export default function Page() {
  const client = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [live, setLive] = useState<Live | null>(null);
  const [error, setError] = useState("");
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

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
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof Error ? failure.message : "Something went wrong");
        setInput(question);
      }
    } finally {
      setLive(null);
      // Refresh even after a failure: the conversation and question may already be saved.
      await client.invalidateQueries({ queryKey: ["messages"] });
      await client.invalidateQueries({ queryKey: ["conversations"] });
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
  const empty = !live && (!selected || (messages.isSuccess && shown.length === 0));

  // Follow the conversation as it grows, but never scroll an empty page.
  const growing = shown.length > 0 || live !== null;
  useEffect(() => {
    if (growing) bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [growing, shown.length, live?.text, live?.stage]);

  return (
    <section className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <aside className="card h-fit space-y-3 p-3 text-sm lg:sticky lg:top-10">
        <motion.button
          whileHover={{ scale: 1.01 }}
          whileTap={{ scale: 0.98 }}
          onClick={() => setSelected(null)}
          disabled={live !== null}
          className="btn-primary w-full justify-start"
        >
          <MessageSquarePlus className="size-4" aria-hidden />
          New conversation
        </motion.button>
        <p className="px-2 pt-2 text-[11px] font-medium tracking-wider text-muted uppercase">Recent</p>
        {conversations.isPending && <div className="skeleton h-24" aria-hidden />}
        {conversations.data?.items.length === 0 && (
          <p className="px-2 text-xs text-muted">No conversations yet.</p>
        )}
        <ul className="max-h-[50vh] space-y-0.5 overflow-y-auto">
          {conversations.data?.items.map((conversation) => (
            <li key={conversation.id} className="relative">
              {conversation.id === selected && (
                <motion.span
                  layoutId="conversation-active"
                  className="absolute inset-0 rounded-lg bg-primary/15 ring-1 ring-primary/30"
                  transition={{ type: "spring", stiffness: 400, damping: 34 }}
                />
              )}
              <button
                onClick={() => setSelected(conversation.id)}
                disabled={live !== null}
                aria-current={conversation.id === selected}
                className="relative flex w-full items-center gap-2 truncate rounded-lg px-2.5 py-2 text-left text-muted transition hover:text-foreground aria-[current=true]:text-foreground"
              >
                <MessageSquareText className="size-3.5 shrink-0" aria-hidden />
                <span className="truncate">{conversation.title}</span>
              </button>
            </li>
          ))}
        </ul>
        {selected && !live && (
          <p className="flex gap-1 border-t border-border pt-3 text-xs">
            <button type="button" onClick={() => rename(selected)} className="btn-ghost flex-1 px-2 py-1.5 text-xs">
              <Pencil className="size-3.5" aria-hidden />
              Rename
            </button>
            <button type="button" onClick={() => remove(selected)} className="btn-danger flex-1 px-2 py-1.5 text-xs">
              <Trash2 className="size-3.5" aria-hidden />
              Delete
            </button>
          </p>
        )}
      </aside>

      <div className="flex min-h-[calc(100vh-8rem)] min-w-0 flex-col">
        <h1 className="sr-only">Chat</h1>
        <div className="flex-1 space-y-5 pb-6 text-sm">
          {empty && (
            <div className="flex flex-col items-center pt-10 text-center md:pt-20">
              <motion.div
                initial={{ scale: 0.5, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={{ type: "spring", stiffness: 200, damping: 16 }}
                className="relative mb-6 grid size-20 place-items-center"
              >
                <span className="absolute inset-0 rounded-full blur-2xl" style={{ background: "var(--brand)", opacity: 0.5, animation: "float 6s ease-in-out infinite" }} />
                <span className="relative grid size-16 place-items-center rounded-2xl text-white" style={{ background: "var(--brand)" }}>
                  <Sparkles className="size-7" aria-hidden />
                </span>
              </motion.div>
              <h2 className="text-3xl font-semibold tracking-tight md:text-4xl">
                <BlurText text="What would you like to know?" />
              </h2>
              <p className="mt-3 max-w-md text-muted">
                Answers come only from documents you can read, and every sentence cites its source.
              </p>
              <div className="mt-8 grid w-full max-w-2xl gap-3 sm:grid-cols-3">
                {SUGGESTIONS.map(({ icon: Icon, text }, index) => (
                  <motion.button
                    key={text}
                    type="button"
                    initial={{ opacity: 0, y: 14 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: 0.3 + index * 0.08, duration: 0.5, ease }}
                    whileHover={{ y: -3 }}
                    onClick={() => setInput(text)}
                    className="card p-4 text-left text-sm text-muted transition-colors hover:text-foreground"
                  >
                    <Icon className="mb-2 size-4 text-accent" aria-hidden />
                    {text}
                  </motion.button>
                ))}
              </div>
            </div>
          )}

          {selected && shown.map((message) => <Bubble key={message.id} message={message} />)}
          <AnimatePresence>
            {live && (
              <>
                <motion.p
                  key="question"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  className="ml-auto max-w-[85%] rounded-2xl rounded-br-md px-4 py-2.5 text-white"
                  style={{ background: "linear-gradient(135deg, rgb(124 92 255 / 0.9), rgb(79 140 255 / 0.85))" }}
                >
                  {live.question}
                </motion.p>
                <motion.div key="answer" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="flex gap-3">
                  <Avatar />
                  <div className="card min-w-0 flex-1 rounded-2xl rounded-tl-md px-4 py-3">
                    <p className="leading-relaxed whitespace-pre-wrap" aria-live="polite">
                      {live.text ? (
                        <span className="caret">{live.text}</span>
                      ) : (
                        <span className="inline-flex items-center gap-3">
                          <TypingDots />
                          <span className="shiny-text">{STAGES[live.stage]}</span>
                        </span>
                      )}
                    </p>
                  </div>
                </motion.div>
              </>
            )}
          </AnimatePresence>
          {error && (
            <p role="alert" className="rounded-xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-danger">
              {error}
            </p>
          )}
          <div ref={bottom} />
        </div>

        <div className="sticky bottom-0 z-10 bg-gradient-to-t from-[var(--background)] from-60% to-transparent pt-8 pb-4">
          <form
            onSubmit={submit}
            className="card flex items-center gap-2 rounded-2xl bg-[rgb(10_14_26/0.85)] p-2 transition focus-within:shadow-[0_0_0_1px_rgb(124_92_255/0.5),0_10px_50px_-10px_rgb(124_92_255/0.6)]"
          >
            <input
              aria-label="Your question"
              value={input}
              maxLength={4000}
              onChange={(event) => setInput(event.target.value)}
              placeholder="Ask about your documents"
              className="min-w-0 flex-1 bg-transparent px-3 py-2.5 text-sm outline-none placeholder:text-muted/70"
            />
            {live ? (
              <motion.button whileTap={{ scale: 0.92 }} type="button" onClick={stop} className="btn-ghost">
                <Square className="size-3.5 fill-current" aria-hidden />
                Stop
              </motion.button>
            ) : (
              <LiquidButton disabled={!input.trim()}>
                Send
                <ArrowUp className="size-4" aria-hidden />
              </LiquidButton>
            )}
          </form>
          <p className="mt-2 text-center text-xs text-muted">
            Answers use only documents you can read. Check the cited passage before relying on one.
          </p>
        </div>
      </div>
    </section>
  );
}
