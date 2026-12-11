"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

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
    <div className="mt-1">
      <button type="button" onClick={() => setOpen(!open)} className="underline">
        {open ? "Hide page" : "View page"}
      </button>
      {open && preview.error && <p className="text-red-600">You can no longer open this.</p>}
      {open && preview.data && (
        <p className="mt-1 max-h-60 overflow-y-auto whitespace-pre-wrap rounded-md border border-border p-2">
          {preview.data.text}
        </p>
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
    <p className="flex gap-3 text-xs text-muted">
      {(["up", "down"] as const).map((rating) => (
        <button
          key={rating}
          type="button"
          aria-pressed={sent === rating}
          onClick={() => void rate(rating)}
          className="underline aria-pressed:font-semibold"
        >
          {rating === "up" ? "Helpful" : "Not helpful"}
        </button>
      ))}
    </p>
  );
}

export function Bubble({ message }: { message: Message }) {
  const mine = message.role === "user";
  return (
    <article className={mine ? "ml-12 rounded-md bg-border px-3 py-2" : "space-y-2 px-1"}>
      <p className="whitespace-pre-wrap">{message.content}</p>
      {message.confidence === "partial" && (
        <p className="text-xs text-muted">Parts that could not be verified were left out.</p>
      )}
      {message.status === "failed" && <p className="text-xs text-red-600">This answer failed.</p>}
      {message.citations.length > 0 && (
        <ul className="space-y-1 border-l-2 border-border pl-3 text-xs">
          {message.citations.map((citation) => (
            <li key={citation.marker}>
              <details>
                <summary>
                  [{citation.marker}] {citation.title}
                  {citation.page ? `, page ${citation.page}` : ""}
                  {citation.section.length ? ` · ${citation.section.join(" › ")}` : ""}
                </summary>
                <q className="text-muted">{citation.quote}</q>
                <Passage documentId={citation.document_id} page={citation.page ?? 1} />
              </details>
            </li>
          ))}
        </ul>
      )}
      {!mine && <Rating messageId={message.id} />}
    </article>
  );
}
