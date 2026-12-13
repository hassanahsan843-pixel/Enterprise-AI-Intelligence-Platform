"use client";

import { motion } from "motion/react";
import { Download, FileStack, FileText, Trash2, UploadCloud } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { EmptyState, Notice, PageHeader, Panel, Skeleton, StatusBadge } from "@/components/ui/kit";
import { item, Stagger } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";
import { fetchMe } from "@/lib/session";
import { LiquidButton } from "@/components/ui/liquid";

const documentsSchema = z.object({
  items: z.array(
    z.object({
      id: z.string(),
      display_id: z.string(),
      title: z.string(),
      status: z.string(),
      classification: z.number(),
    }),
  ),
});

const LEVELS = ["Public", "Internal", "Confidential", "Restricted"];
const SETTLED = new Set(["published", "failed", "rejected"]);
const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.csv,.txt,.md,.html,.htm,.eml,.png,.jpg,.jpeg";
const input = "input";
const LEVEL_COLORS = ["var(--success)", "var(--accent)", "var(--warning)", "var(--danger)"];

export default function Page() {
  const client = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [fileName, setFileName] = useState("");
  const me = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false });
  const documents = useQuery({
    queryKey: ["documents"],
    queryFn: () => apiFetch("/api/v1/documents?limit=100", documentsSchema),
    // Poll only while something is still being processed.
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => !SETTLED.has(d.status)) ? 2000 : false,
  });
  const can = (permission: string) => me.data?.permissions.includes(permission) ?? false;

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    setMessage("");
    try {
      await action();
      setMessage(done);
      await client.invalidateQueries({ queryKey: ["documents"] });
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    if (data.get("everyone")) data.append("acl", "tenant");
    data.delete("everyone");
    void run(async () => {
      await apiFetch("/api/v1/documents", z.unknown(), { method: "POST", body: data });
      form.current?.reset();
      setFileName("");
    }, "Uploaded. Processing has started.");
  }

  function remove(id: string, title: string) {
    if (!window.confirm(`Delete "${title}"? This cannot be undone.`)) return;
    void run(
      () => apiFetch(`/api/v1/documents/${id}`, z.null(), { method: "DELETE" }),
      "Deleted.",
    );
  }

  const items = documents.data?.items ?? [];
  const published = items.filter((d) => d.status === "published").length;

  return (
    <section>
      <PageHeader
        icon={FileStack}
        title="Documents"
        subtitle={
          documents.data
            ? `${items.length} document${items.length === 1 ? "" : "s"} · ${published} published`
            : "Your organization's knowledge, with access checked on every read."
        }
      />

      {can("documents.upload") && (
        <Panel title="Upload a document" icon={UploadCloud} className="mb-6">
          <form ref={form} onSubmit={upload} className="grid gap-4 text-sm md:grid-cols-2 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_12rem]">
            <label className="label">
              File
              <span className="relative flex cursor-pointer items-center gap-3 rounded-xl border border-dashed border-border-strong bg-white/[0.02] px-4 py-3 text-sm transition hover:border-primary/60 hover:bg-primary/5 focus-within:border-primary/70">
                <UploadCloud className="size-5 shrink-0 text-accent" aria-hidden />
                <span className="truncate text-foreground">{fileName || "Choose a file (PDF, Office, text, image)"}</span>
                <input
                  name="file"
                  type="file"
                  required
                  accept={ACCEPT}
                  onChange={(event) => setFileName(event.target.files?.[0]?.name ?? "")}
                  className="absolute inset-0 cursor-pointer opacity-0"
                />
              </span>
            </label>
            <label className="label">
              Title
              <input name="title" required maxLength={200} className={input} />
            </label>
            <label className="label">
              Classification
              <select name="classification" defaultValue="1" className={input}>
                {LEVELS.map((label, level) => (
                  <option key={label} value={level}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex flex-wrap items-center justify-between gap-3 md:col-span-2 xl:col-span-3">
              <label className="flex cursor-pointer items-center gap-2.5 text-sm text-muted">
                <input name="everyone" type="checkbox" className="size-4 accent-[var(--primary)]" />
                Everyone in the company can read it
              </label>
              <LiquidButton disabled={busy}>
                <UploadCloud className="size-4" aria-hidden />
                Upload
              </LiquidButton>
            </div>
          </form>
        </Panel>
      )}

      <div className="mb-4">
        <Notice message={message} />
      </div>

      {documents.isPending && <Skeleton rows={4} />}
      {documents.data?.items.length === 0 && (
        <EmptyState icon={FileText} title="No documents yet." hint="Uploaded files are scanned, parsed and indexed before they can be searched." />
      )}
      {documents.error && <p className="text-sm text-danger">{documents.error.message}</p>}

      {!!items.length && (
        <div className="card table-wrap p-1">
          <table className="data-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>Title</th>
                <th>Classification</th>
                <th>Status</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <Stagger as="tbody" onScroll={false}>
              {items.map((document) => (
                <motion.tr key={document.id} variants={item}>
                  <td className="font-mono text-xs text-muted">{document.display_id}</td>
                  <td className="font-medium">
                    <span className="flex items-center gap-2">
                      <FileText className="size-4 shrink-0 text-muted" aria-hidden />
                      {document.title}
                    </span>
                  </td>
                  <td>
                    <span className="inline-flex items-center gap-1.5 text-xs">
                      <span className="size-1.5 rounded-full" style={{ background: LEVEL_COLORS[document.classification] }} />
                      {LEVELS[document.classification]}
                    </span>
                  </td>
                  <td>
                    <StatusBadge status={document.status} />
                  </td>
                  <td className="text-right whitespace-nowrap">
                    <span className="inline-flex gap-1">
                      {(document.status === "published" || document.status === "updating") && (
                        <a className="btn-ghost px-2.5 py-1.5 text-xs" href={`/backend/api/v1/documents/${document.id}/download`}>
                          <Download className="size-3.5" aria-hidden />
                          Download
                        </a>
                      )}
                      {can("documents.manage") && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => remove(document.id, document.title)}
                          className="btn-danger px-2.5 py-1.5 text-xs"
                        >
                          <Trash2 className="size-3.5" aria-hidden />
                          Delete
                        </button>
                      )}
                    </span>
                  </td>
                </motion.tr>
              ))}
            </Stagger>
          </table>
        </div>
      )}
    </section>
  );
}
