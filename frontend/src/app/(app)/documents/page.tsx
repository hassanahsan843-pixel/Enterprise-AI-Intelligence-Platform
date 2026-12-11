"use client";

import { useRef, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";
import { fetchMe } from "@/lib/session";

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
const input = "rounded-md border border-border bg-transparent px-3 py-2";

export default function Page() {
  const client = useQueryClient();
  const form = useRef<HTMLFormElement>(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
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
    }, "Uploaded. Processing has started.");
  }

  function remove(id: string, title: string) {
    if (!window.confirm(`Delete "${title}"? This cannot be undone.`)) return;
    void run(
      () => apiFetch(`/api/v1/documents/${id}`, z.null(), { method: "DELETE" }),
      "Deleted.",
    );
  }

  return (
    <section className="space-y-6">
      <h1 className="text-xl font-semibold">Documents</h1>

      {can("documents.upload") && (
        <form ref={form} onSubmit={upload} className="flex flex-wrap items-end gap-3 text-sm">
          <label className="flex flex-col gap-1">
            File
            <input name="file" type="file" required accept={ACCEPT} className={input} />
          </label>
          <label className="flex flex-col gap-1">
            Title
            <input name="title" required maxLength={200} className={input} />
          </label>
          <label className="flex flex-col gap-1">
            Classification
            <select name="classification" defaultValue="1" className={input}>
              {LEVELS.map((label, level) => (
                <option key={label} value={level}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 py-2">
            <input name="everyone" type="checkbox" />
            Everyone in the company can read it
          </label>
          <button disabled={busy} className="rounded-md border border-border bg-border px-4 py-2">
            Upload
          </button>
        </form>
      )}

      <p role="status" className="text-sm">
        {message}
      </p>

      {documents.data?.items.length === 0 && <p className="text-sm text-muted">No documents yet.</p>}
      {documents.error && <p className="text-sm text-red-600">{documents.error.message}</p>}

      {!!documents.data?.items.length && (
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-border">
              <th className="py-2">ID</th>
              <th>Title</th>
              <th>Classification</th>
              <th>Status</th>
              <th>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {documents.data.items.map((document) => (
              <tr key={document.id} className="border-b border-border">
                <td className="py-2 font-mono text-xs">{document.display_id}</td>
                <td>{document.title}</td>
                <td>{LEVELS[document.classification]}</td>
                <td>{document.status.replace("_", " ")}</td>
                <td className="space-x-3 text-right">
                  {(document.status === "published" || document.status === "updating") && (
                    <a className="underline" href={`/backend/api/v1/documents/${document.id}/download`}>
                      Download
                    </a>
                  )}
                  {can("documents.manage") && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => remove(document.id, document.title)}
                      className="underline"
                    >
                      Delete
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
