"use client";

import { AnimatePresence, motion } from "motion/react";
import {
  Archive,
  ArchiveRestore,
  ArrowUp,
  Bookmark,
  Download,
  FileSearch,
  FolderKanban,
  MessageSquarePlus,
  MessageSquareText,
  Pencil,
  Pin,
  PinOff,
  Save,
  Share2,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
} from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import {
  bookmarksSchema,
  conversationSchema,
  conversationsPath,
  conversationsSchema,
  EXPORT_FORMATS,
  exportConversation,
  ordered,
  savedPromptsSchema,
  send,
  sharePrincipal,
  workspacesSchema,
  type View,
} from "@/components/chat/library";
import { Markdown } from "@/components/chat/markdown";
import { Avatar, Bubble, messageSchema } from "@/components/chat/message";
import { LiquidButton } from "@/components/ui/liquid";
import { BlurText, TypingDots, ease } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";
import { streamAnswer } from "@/lib/chat-stream";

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

const VIEWS: [View, string][] = [
  ["recent", "Recent"],
  ["archived", "Archived"],
  ["shared", "Shared"],
];

export default function Page() {
  const client = useQueryClient();
  const [view, setView] = useState<View>("recent");
  const [workspace, setWorkspace] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [live, setLive] = useState<Live | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const conversations = useQuery({
    queryKey: ["conversations", view, workspace],
    queryFn: () => apiFetch(conversationsPath(view, workspace), conversationsSchema),
  });
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: () => apiFetch("/api/v1/workspaces?limit=100", workspacesSchema),
  });
  const prompts = useQuery({
    queryKey: ["saved-prompts"],
    queryFn: () => apiFetch("/api/v1/saved-prompts?limit=100", savedPromptsSchema),
  });
  const bookmarks = useQuery({
    queryKey: ["bookmarks"],
    queryFn: () => apiFetch("/api/v1/bookmarks?limit=100", bookmarksSchema),
  });
  const messages = useQuery({
    queryKey: ["messages", selected],
    queryFn: () =>
      apiFetch(`/api/v1/chat/conversations/${selected}/messages?limit=100`, messagesSchema),
    enabled: selected !== null,
    // A regenerated answer is written in the background; look again until it is done.
    refetchInterval: (query) =>
      query.state.data?.items.some((m) => m.status === "streaming") ? 1500 : false,
  });

  useEffect(() => () => abort.current?.abort(), []);

  const current = conversations.data?.items.find((c) => c.id === selected);
  const readOnly = view === "shared";
  const marked = new Set(bookmarks.data?.items.map((b) => b.message_id));

  async function refresh(...keys: string[]) {
    await Promise.all(keys.map((key) => client.invalidateQueries({ queryKey: [key] })));
  }

  async function attempt(action: () => Promise<unknown>, done?: string) {
    setError("");
    setNotice("");
    try {
      await action();
      if (done) setNotice(done);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Something went wrong");
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const question = input.trim();
    if (!question || live || readOnly) return;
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
          body: JSON.stringify(workspace ? { workspace_id: workspace } : {}),
        });
        id = created.id;
        setSelected(id);
      }
      setInput("");
      await streamAnswer(id, question, controller.signal, (name, data) => {
        setLive((now) => {
          if (!now) return now;
          if (name === "answer_start") return { ...now, messageId: String(data.message_id) };
          if (name === "status") return { ...now, stage: String(data.stage) };
          if (name === "answer_delta") return { ...now, text: now.text + data.text };
          return now;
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
      await refresh("messages", "conversations");
    }
  }

  function rename(id: string) {
    const title = window.prompt("New name")?.trim();
    if (title)
      void attempt(async () => {
        await send(`/api/v1/chat/conversations/${id}`, "PATCH", { title });
        await refresh("conversations");
      });
  }

  function flag(id: string, change: { pinned?: boolean; archived?: boolean }) {
    void attempt(async () => {
      await send(`/api/v1/chat/conversations/${id}`, "PATCH", change);
      if (change.archived !== undefined) setSelected(null);
      await refresh("conversations");
    });
  }

  function remove(id: string) {
    if (!window.confirm("Delete this conversation?")) return;
    setSelected(null);
    void attempt(async () => {
      await send(`/api/v1/chat/conversations/${id}`, "DELETE");
      await refresh("conversations", "bookmarks");
    });
  }

  function share(id: string) {
    const answer = window.prompt("Share with (a colleague's email address)");
    if (!answer) return;
    const principal = sharePrincipal(answer);
    if (!principal) {
      setError("Enter an email address.");
      return;
    }
    void attempt(
      () => send(`/api/v1/chat/conversations/${id}/share`, "POST", { principal }),
      `Shared with ${answer.trim()}. They can read it, not change it.`,
    );
  }

  function download(id: string, format: string) {
    void attempt(async () => {
      const url = await exportConversation(id, format);
      window.location.assign(url);
    });
  }

  function bookmark(id: string, on: boolean) {
    void attempt(async () => {
      await send(on ? "/api/v1/bookmarks" : `/api/v1/bookmarks/${id}`, on ? "POST" : "DELETE", on ? { message_id: id } : undefined);
      await refresh("bookmarks");
    });
  }

  function regenerate(id: string) {
    void attempt(async () => {
      await send(`/api/v1/chat/messages/${id}/regenerate`, "POST");
      await refresh("messages");
    });
  }

  function newWorkspace() {
    const name = window.prompt("Workspace name")?.trim();
    if (!name) return;
    const types = window.prompt("Only these document types (comma-separated, empty for all)") ?? "";
    const document_types = types.split(",").map((t) => t.trim()).filter(Boolean);
    void attempt(async () => {
      const made = z.object({ id: z.string() }).parse(
        await send("/api/v1/workspaces", "POST", { name, document_filter: { document_types } }),
      );
      await refresh("workspaces");
      setWorkspace(made.id);
      setSelected(null);
    });
  }

  function savePrompt() {
    const body = input.trim();
    const title = body && window.prompt("Save this question as", body.slice(0, 60))?.trim();
    if (!title) return;
    void attempt(async () => {
      await send("/api/v1/saved-prompts", "POST", { title, body });
      await refresh("saved-prompts");
    }, "Saved. It appears when you start a new conversation.");
  }

  async function stop() {
    if (!live?.messageId) return;
    await send(`/api/v1/chat/messages/${live.messageId}/cancel`, "POST");
  }

  // While an answer streams, the saved copies of this question and answer are not shown twice.
  const saved = messages.data?.items ?? [];
  const shown = live ? saved.filter((m) => m.id !== live.messageId && m.status !== "streaming") : saved;
  const empty = !live && (!selected || (messages.isSuccess && shown.length === 0));

  // Follow the conversation as it grows, but never scroll an empty page.
  const growing = shown.length > 0 || live !== null;
  useEffect(() => {
    if (growing) bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [growing, shown.length, live?.text, live?.stage]);

  const action = "btn-ghost px-2 py-1.5 text-xs";
  return (
    <section className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[17rem_minmax(0,1fr)]">
      <aside className="card h-fit min-w-0 space-y-3 p-3 text-sm lg:sticky lg:top-10">
        <motion.button
          whileHover={{ scale: 1.01 }}
          whileTap={{ scale: 0.98 }}
          onClick={() => {
            setSelected(null);
            if (view === "shared") setView("recent");
          }}
          disabled={live !== null}
          className="btn-primary w-full justify-start"
        >
          <MessageSquarePlus className="size-4" aria-hidden />
          New conversation
        </motion.button>

        <label className="label">
          <span className="flex items-center gap-1.5">
            <FolderKanban className="size-3.5" aria-hidden /> Workspace
          </span>
          <select
            className="input py-1.5"
            value={workspace ?? ""}
            onChange={(event) => {
              if (event.target.value === "+") return newWorkspace();
              setWorkspace(event.target.value || null);
              setSelected(null);
            }}
          >
            <option value="">All documents</option>
            {workspaces.data?.items.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
            <option value="+">New workspace…</option>
          </select>
        </label>

        <div role="tablist" aria-label="Conversations" className="flex gap-1 rounded-xl border border-border p-1 text-xs">
          {VIEWS.map(([value, label]) => (
            <button
              key={value}
              role="tab"
              type="button"
              aria-selected={view === value}
              onClick={() => {
                setView(value);
                setSelected(null);
              }}
              className="flex-1 rounded-lg px-2 py-1.5 text-muted transition aria-selected:bg-primary/15 aria-selected:text-foreground"
            >
              {label}
            </button>
          ))}
        </div>

        {conversations.isPending && <div className="skeleton h-24" aria-hidden />}
        {conversations.data?.items.length === 0 && (
          <p className="px-2 text-xs text-muted">
            {view === "shared" ? "Nothing has been shared with you." : "No conversations here."}
          </p>
        )}
        <ul className="max-h-[40vh] space-y-0.5 overflow-y-auto">
          {ordered(conversations.data?.items ?? []).map((conversation) => (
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
                {conversation.pinned ? (
                  <Pin className="size-3.5 shrink-0 text-accent" aria-label="Pinned" />
                ) : (
                  <MessageSquareText className="size-3.5 shrink-0" aria-hidden />
                )}
                <span className="truncate">{conversation.title}</span>
              </button>
            </li>
          ))}
        </ul>

        {selected && !live && (
          <div className="space-y-2 border-t border-border pt-3">
            {!readOnly && current && (
              <p className="grid grid-cols-2 gap-1">
                <button type="button" onClick={() => rename(selected)} className={action}>
                  <Pencil className="size-3.5" aria-hidden /> Rename
                </button>
                <button type="button" onClick={() => flag(selected, { pinned: !current.pinned })} className={action}>
                  {current.pinned ? <PinOff className="size-3.5" aria-hidden /> : <Pin className="size-3.5" aria-hidden />}
                  {current.pinned ? "Unpin" : "Pin"}
                </button>
                <button type="button" onClick={() => flag(selected, { archived: !current.archived })} className={action}>
                  {current.archived ? <ArchiveRestore className="size-3.5" aria-hidden /> : <Archive className="size-3.5" aria-hidden />}
                  {current.archived ? "Restore" : "Archive"}
                </button>
                <button type="button" onClick={() => share(selected)} className={action}>
                  <Share2 className="size-3.5" aria-hidden /> Share
                </button>
              </p>
            )}
            <label className="flex items-center gap-2 text-xs text-muted">
              <Download className="size-3.5 shrink-0" aria-hidden />
              <select
                aria-label="Export conversation"
                className="input py-1.5 text-xs"
                value=""
                onChange={(event) => event.target.value && download(selected, event.target.value)}
              >
                <option value="">Export as…</option>
                {EXPORT_FORMATS.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            {!readOnly && (
              <button type="button" onClick={() => remove(selected)} className="btn-danger w-full px-2 py-1.5 text-xs">
                <Trash2 className="size-3.5" aria-hidden /> Delete
              </button>
            )}
          </div>
        )}

        {(bookmarks.data?.items.length ?? 0) > 0 && (
          <details className="border-t border-border pt-3">
            <summary className="flex cursor-pointer items-center gap-1.5 px-1 text-[11px] font-medium tracking-wider text-muted uppercase">
              <Bookmark className="size-3.5" aria-hidden /> Bookmarks ({bookmarks.data?.items.length})
            </summary>
            <ul className="mt-2 max-h-48 space-y-1 overflow-y-auto">
              {bookmarks.data?.items.map((b) => (
                <li key={b.message_id}>
                  <button
                    type="button"
                    onClick={() => {
                      setView("recent");
                      setWorkspace(null);
                      setSelected(b.conversation_id);
                    }}
                    className="w-full truncate rounded-lg px-2 py-1.5 text-left text-xs text-muted transition hover:bg-tint/5 hover:text-foreground"
                  >
                    {b.excerpt}
                  </button>
                </li>
              ))}
            </ul>
          </details>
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
                {[
                  ...(prompts.data?.items ?? []).map((p) => ({ icon: Save, text: p.body, label: p.title })),
                  ...SUGGESTIONS.map((s) => ({ ...s, label: s.text })),
                ]
                  .slice(0, 6)
                  .map(({ icon: Icon, text, label }, index) => (
                    <motion.button
                      key={`${label}-${index}`}
                      type="button"
                      initial={{ opacity: 0, y: 14 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ delay: 0.3 + index * 0.08, duration: 0.5, ease }}
                      whileHover={{ y: -3 }}
                      onClick={() => setInput(text)}
                      className="card p-4 text-left text-sm text-muted transition-colors hover:text-foreground"
                    >
                      <Icon className="mb-2 size-4 text-accent" aria-hidden />
                      {label}
                    </motion.button>
                  ))}
              </div>
            </div>
          )}

          {selected &&
            shown.map((message) => (
              <Bubble
                key={message.id}
                message={message}
                readOnly={readOnly}
                bookmarked={marked.has(message.id)}
                onBookmark={bookmark}
                onRegenerate={regenerate}
              />
            ))}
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
                  <div className="card min-w-0 flex-1 rounded-2xl rounded-tl-md px-4 py-3" aria-live="polite">
                    {live.text ? (
                      <div className="caret">
                        <Markdown text={live.text} />
                      </div>
                    ) : (
                      <span className="inline-flex items-center gap-3">
                        <TypingDots />
                        <span className="shiny-text">{STAGES[live.stage]}</span>
                      </span>
                    )}
                  </div>
                </motion.div>
              </>
            )}
          </AnimatePresence>
          {notice && (
            <p role="status" className="rounded-xl border border-success/30 bg-success/10 px-3.5 py-2.5 text-success">
              {notice}
            </p>
          )}
          {error && (
            <p role="alert" className="rounded-xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-danger">
              {error}
            </p>
          )}
          <div ref={bottom} />
        </div>

        <div className="sticky bottom-0 z-10 bg-gradient-to-t from-[var(--background)] from-60% to-transparent pt-8 pb-4">
          {readOnly ? (
            <p className="card rounded-2xl p-4 text-center text-xs text-muted">
              This conversation was shared with you. You can read and export it, not continue it.
            </p>
          ) : (
            <form
              onSubmit={submit}
              className="card flex items-center gap-2 rounded-2xl bg-[var(--composer)] p-2 transition focus-within:shadow-[0_0_0_1px_rgb(124_92_255/0.5),0_10px_50px_-10px_rgb(124_92_255/0.6)]"
            >
              <input
                aria-label="Your question"
                value={input}
                maxLength={4000}
                onChange={(event) => setInput(event.target.value)}
                placeholder="Ask about your documents"
                className="min-w-0 flex-1 bg-transparent px-3 py-2.5 text-sm outline-none placeholder:text-muted/70"
              />
              {!live && input.trim() && (
                <button type="button" onClick={savePrompt} aria-label="Save as a prompt" title="Save as a prompt" className="btn-ghost px-2.5">
                  <Save className="size-4" aria-hidden />
                </button>
              )}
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
          )}
          <p className="mt-2 text-center text-xs text-muted">
            Answers use only documents you can read. Check the cited passage before relying on one.
          </p>
        </div>
      </div>
    </section>
  );
}
