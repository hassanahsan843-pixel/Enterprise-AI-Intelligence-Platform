"use client";

import { motion } from "motion/react";
import {
  AlertTriangle,
  Bookmark,
  BookOpen,
  Bot,
  ChevronRight,
  Copy,
  RefreshCw,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { Markdown } from "@/components/chat/markdown";
import { ease } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";

const citationSchema = z.object({
  marker: z.string(),
  document_id: z.string(),
  title: z.string(),
  page: z.number().nullable(),
  section: z.array(z.string()),
  quote: z.string(),
});
export const messageSchema = z.object({
  id: z.string(),
  role: z.string(),
  content: z.string(),
  status: z.string(),
  confidence: z.string().nullable(),
  citations: z.array(citationSchema),
});
export type Message = z.infer<typeof messageSchema>;

const previewSchema = z.object({ text: z.string(), page: z.number(), page_count: z.number() });

/** The cited page as extracted text. The server checks access again on every open. */
function Passage({ documentId, page }: { documentId: string; page: number }) {
  const [open, setOpen] = useState(false);
  const preview = useQuery({
    queryKey: ["preview", documentId, page],
    queryFn: () =>
      apiFetch(`/api/v1/documents/${documentId}/preview?page=${page}`, previewSchema),
    enabled: open,
    retry: false,
    // Never show a cached copy after access has been removed.
    gcTime: 0,
  });
  return (
    <div className="mt-2">
      <button type="button" onClick={() => setOpen(!open)} className="link inline-flex items-center gap-1 text-xs">
        <BookOpen className="size-3.5" aria-hidden />
        {open ? "Hide page" : "View page"}
      </button>
      {open && preview.error && <p className="mt-1 text-danger">You can no longer open this.</p>}
      {open && preview.data && (
        <motion.p
          initial={{ opacity: 0, height: 0 }}
          animate={{ opacity: 1, height: "auto" }}
          className="mt-2 max-h-60 overflow-y-auto rounded-xl border border-border bg-tint/5 p-3 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-muted"
        >
          {preview.data.text}
        </motion.p>
      )}
    </div>
  );
}

/** Thumbs up or down on an answer. */
function Rating({ messageId }: { messageId: string }) {
  const [sent, setSent] = useState("");
  async function rate(rating: "up" | "down") {
    await apiFetch("/api/v1/feedback", z.unknown(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: messageId, rating }),
    });
    setSent(rating);
  }
  return (
    <p className="flex gap-1 text-xs text-muted">
      {(["up", "down"] as const).map((rating) => {
        const Icon = rating === "up" ? ThumbsUp : ThumbsDown;
        return (
          <motion.button
            key={rating}
            type="button"
            whileTap={{ scale: 0.85 }}
            aria-pressed={sent === rating}
            onClick={() => void rate(rating)}
            className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 transition hover:bg-tint/5 hover:text-foreground aria-pressed:bg-primary/15 aria-pressed:font-semibold aria-pressed:text-foreground"
          >
            <Icon className="size-3.5" aria-hidden />
            {rating === "up" ? "Helpful" : "Not helpful"}
          </motion.button>
        );
      })}
    </p>
  );
}

export function Avatar() {
  return (
    <span
      aria-hidden
      className="grid size-8 shrink-0 place-items-center rounded-xl text-white"
      style={{ background: "var(--brand)", boxShadow: "0 0 20px -4px rgb(124 92 255 / 0.8)" }}
    >
      <Bot className="size-4" />
    </span>
  );
}

/** Copy, bookmark and regenerate. Bookmarks are listed in the chat sidebar. */
function Actions({
  message,
  bookmarked,
  onBookmark,
  onRegenerate,
}: {
  message: Message;
  bookmarked?: boolean;
  onBookmark?: (id: string, on: boolean) => void;
  onRegenerate?: (id: string) => void;
}) {
  const [copied, setCopied] = useState(false);
  const button =
    "inline-flex items-center gap-1.5 rounded-lg px-2 py-1 transition hover:bg-tint/5 hover:text-foreground";
  return (
    <p className="flex flex-wrap gap-1 text-xs text-muted">
      <button
        type="button"
        className={button}
        onClick={() => {
          void navigator.clipboard?.writeText(message.content);
          setCopied(true);
        }}
      >
        <Copy className="size-3.5" aria-hidden />
        {copied ? "Copied" : "Copy"}
      </button>
      {onBookmark && (
        <button
          type="button"
          className={`${button} aria-pressed:text-foreground`}
          aria-pressed={bookmarked}
          onClick={() => onBookmark(message.id, !bookmarked)}
        >
          <Bookmark className={`size-3.5 ${bookmarked ? "fill-current" : ""}`} aria-hidden />
          {bookmarked ? "Bookmarked" : "Bookmark"}
        </button>
      )}
      {onRegenerate && (
        <button type="button" className={button} onClick={() => onRegenerate(message.id)}>
          <RefreshCw className="size-3.5" aria-hidden />
          Regenerate
        </button>
      )}
    </p>
  );
}

export type BubbleProps = {
  message: Message;
  bookmarked?: boolean;
  onBookmark?: (id: string, on: boolean) => void;
  onRegenerate?: (id: string) => void;
  /** Shared conversations are read-only: no rating or regenerating. */
  readOnly?: boolean;
};

export function Bubble({ message, bookmarked, onBookmark, onRegenerate, readOnly }: BubbleProps) {
  const mine = message.role === "user";
  if (mine) {
    return (
      <motion.article
        initial={{ opacity: 0, y: 10, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.35, ease }}
        className="ml-auto max-w-[85%] rounded-2xl rounded-br-md px-4 py-2.5 text-white shadow-lg"
        style={{ background: "linear-gradient(135deg, rgb(124 92 255 / 0.9), rgb(79 140 255 / 0.85))" }}
      >
        <p className="whitespace-pre-wrap">{message.content}</p>
      </motion.article>
    );
  }
  return (
    <motion.article
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease }}
      className="flex gap-3"
    >
      <Avatar />
      <div className="min-w-0 flex-1 space-y-3">
        <div className="card rounded-2xl rounded-tl-md px-4 py-3">
          <Markdown text={message.content} />
          {message.confidence === "partial" && (
            <p className="mt-2 flex items-center gap-1.5 text-xs text-warning">
              <AlertTriangle className="size-3.5" aria-hidden />
              Parts that could not be verified were left out.
            </p>
          )}
          {message.status === "failed" && <p className="mt-2 text-xs text-danger">This answer failed.</p>}
        </div>
        {message.citations.length > 0 && (
          <ul className="space-y-1.5 text-xs">
            {message.citations.map((citation) => (
              <li key={citation.marker}>
                <details className="group rounded-xl border border-border bg-tint/[0.02] px-3 py-2 transition open:bg-tint/[0.04]">
                  <summary className="flex cursor-pointer list-none items-center gap-2 [&::-webkit-details-marker]:hidden">
                    <ChevronRight className="size-3.5 shrink-0 text-muted transition-transform group-open:rotate-90" aria-hidden />
                    <span className="min-w-0 truncate">
                      [{citation.marker}] {citation.title}
                      {citation.page ? `, page ${citation.page}` : ""}
                      {citation.section.length ? ` · ${citation.section.join(" › ")}` : ""}
                    </span>
                  </summary>
                  <q className="mt-2 block border-l-2 border-primary/60 pl-3 text-muted italic">{citation.quote}</q>
                  <Passage documentId={citation.document_id} page={citation.page ?? 1} />
                </details>
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-center gap-1">
          {!readOnly && <Rating messageId={message.id} />}
          <Actions
            message={message}
            bookmarked={bookmarked}
            onBookmark={onBookmark}
            onRegenerate={readOnly || message.status === "streaming" ? undefined : onRegenerate}
          />
        </div>
      </div>
    </motion.article>
  );
}
