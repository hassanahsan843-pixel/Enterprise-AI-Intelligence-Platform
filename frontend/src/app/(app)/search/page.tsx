"use client";

import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";

const resultsSchema = z.object({
  items: z.array(
    z.object({
      document_id: z.string(),
      title: z.string(),
      snippet: z.string(),
      page: z.number().nullable(),
      section: z.array(z.string()),
    }),
  ),
});

/** Matches arrive between ⟦ and ⟧. Everything is rendered as text, never as HTML. */
function Snippet({ text }: { text: string }) {
  return (
    <p className="text-muted">
      {text.split(/[⟦⟧]/).map((part, index) =>
        index % 2 ? <mark key={index}>{part}</mark> : <span key={index}>{part}</span>,
      )}
    </p>
  );
}

export default function Page() {
  const [query, setQuery] = useState("");
  const search = useMutation({
    mutationFn: (value: string) =>
      apiFetch("/api/v1/search", resultsSchema, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: value }),
      }),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (query.trim()) search.mutate(query.trim());
  }

  return (
    <section className="max-w-3xl space-y-6">
      <h1 className="text-xl font-semibold">Knowledge search</h1>
      <form onSubmit={submit} className="flex gap-3" role="search">
        <input
          aria-label="Search documents"
          value={query}
          maxLength={2000}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search the documents you can read"
          className="flex-1 rounded-md border border-border bg-transparent px-3 py-2"
        />
        <button
          disabled={search.isPending}
          className="rounded-md border border-border bg-border px-4 py-2"
        >
          Search
        </button>
      </form>

      <div aria-live="polite" className="space-y-4 text-sm">
        {search.isPending && <p>Searching…</p>}
        {search.error && <p className="text-red-600">{search.error.message}</p>}
        {search.data?.items.length === 0 && <p className="text-muted">Nothing found.</p>}
        {search.data?.items.map((hit) => (
          <article key={hit.document_id} className="space-y-1 border-b border-border pb-3">
            <h2 className="font-medium">{hit.title}</h2>
            <p className="text-xs">
              {hit.section.join(" › ")}
              {hit.page ? ` · page ${hit.page}` : ""}
            </p>
            <Snippet text={hit.snippet} />
          </article>
        ))}
      </div>
    </section>
  );
}
