"use client";

import { motion } from "motion/react";
import { FileText, Search, SearchX } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { z } from "zod";

import { EmptyState, PageHeader, Skeleton } from "@/components/ui/kit";
import { ease } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";
import { LiquidButton } from "@/components/ui/liquid";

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
    <p className="leading-relaxed text-muted">
      {text.split(/[⟦⟧]/).map((part, index) =>
        index % 2 ? (
          <mark key={index} className="rounded bg-primary/25 px-0.5 text-foreground">
            {part}
          </mark>
        ) : (
          <span key={index}>{part}</span>
        ),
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
    <section className="mx-auto max-w-3xl">
      <PageHeader
        icon={Search}
        title="Knowledge search"
        subtitle="Hybrid keyword and meaning search across every document you can read."
      />
      <form
        onSubmit={submit}
        role="search"
        className="card mb-8 flex items-center gap-2 rounded-2xl p-2 transition focus-within:shadow-[0_0_0_1px_rgb(124_92_255/0.5),0_10px_50px_-10px_rgb(124_92_255/0.6)]"
      >
        <Search className="ml-2 size-4 shrink-0 text-muted" aria-hidden />
        <input
          aria-label="Search documents"
          value={query}
          maxLength={2000}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search the documents you can read"
          className="min-w-0 flex-1 bg-transparent px-2 py-2.5 text-sm outline-none placeholder:text-muted/70"
        />
        <LiquidButton disabled={search.isPending}>
          Search
        </LiquidButton>
      </form>

      <div aria-live="polite" className="space-y-3 text-sm">
        {search.isPending && (
          <>
            <p className="sr-only">Searching…</p>
            <Skeleton rows={3} />
          </>
        )}
        {search.error && (
          <p className="rounded-xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-danger">
            {search.error.message}
          </p>
        )}
        {search.data?.items.length === 0 && (
          <EmptyState icon={SearchX} title="Nothing found." hint="Try other words, or a document code such as POL-2026-14." />
        )}
        {search.data && search.data.items.length > 0 && (
          <p className="text-xs text-muted">
            {search.data.items.length} result{search.data.items.length === 1 ? "" : "s"}
          </p>
        )}
        {search.data?.items.map((hit, index) => (
          <motion.article
            key={hit.document_id}
            initial={{ opacity: 0, y: 14, filter: "blur(4px)" }}
            animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
            transition={{ delay: index * 0.06, duration: 0.45, ease }}
            whileHover={{ y: -2 }}
            className="card group space-y-2 p-5"
          >
            <div className="flex items-start gap-3">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-white/5 transition group-hover:bg-primary/20">
                <FileText className="size-4 text-accent" aria-hidden />
              </span>
              <div className="min-w-0">
                <h2 className="font-medium">{hit.title}</h2>
                <p className="text-xs text-muted">
                  {hit.section.join(" › ")}
                  {hit.page ? ` · page ${hit.page}` : ""}
                </p>
              </div>
            </div>
            <Snippet text={hit.snippet} />
          </motion.article>
        ))}
      </div>
    </section>
  );
}
