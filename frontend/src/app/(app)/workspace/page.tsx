"use client";

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";
import { useCan } from "@/lib/permissions";

const runSchema = z.object({
  id: z.string(),
  type: z.string(),
  status: z.string(),
  created_at: z.string(),
  error: z.string().nullable(),
  result: z.object({ sections: z.array(z.looseObject({ type: z.string() })) }).nullable(),
});
const documentsSchema = z.object({
  items: z.array(z.object({ id: z.string(), title: z.string(), status: z.string() })),
});
const approvalsSchema = z.array(
  z.object({ id: z.string(), reason: z.string(), created_at: z.string() }),
);

const TASKS: [string, string][] = [
  ["compare", "Compare two documents"],
  ["summarize", "Summarize documents"],
  ["contradiction_check", "Find contradicting figures"],
  ["analytics", "Business figures"],
];
const control = "rounded-md border border-border bg-background px-3 py-2";
const post = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** Every section kind as a plain table. */
function Section({ section }: { section: Record<string, unknown> & { type: string } }) {
  const lists = (section.differences ??
    section.contradictions ??
    section.rows ??
    (section.documents as { title: string; points: object[] }[] | undefined)?.flatMap((d) =>
      d.points.map((p) => ({ document: d.title, ...p })),
    ) ??
    []) as Record<string, unknown>[];
  const columns = Object.keys(lists[0] ?? {}).filter(
    (key) => key !== "source" && !key.endsWith("_source"),
  );
  if (!lists.length) return <p className="text-muted">Nothing found.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left">
        <thead>
          <tr className="border-b border-border">
            {columns.map((column) => (
              <th key={column} className="py-1 pr-3 capitalize">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {lists.map((row, index) => (
            <tr key={index} className="border-b border-border align-top">
              {columns.map((column) => (
                <td key={column} className="py-1 pr-3">
                  {String(row[column] ?? "")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function Page() {
  const client = useQueryClient();
  const { can } = useCan();
  const [task, setTask] = useState("compare");
  const [message, setMessage] = useState("");
  const runs = useQuery({
    queryKey: ["workflows"],
    queryFn: () => apiFetch("/api/v1/workflows", z.array(runSchema)),
    refetchInterval: (query) =>
      query.state.data?.some((r) => r.status === "pending" || r.status === "running")
        ? 1500
        : false,
  });
  const documents = useQuery({
    queryKey: ["documents"],
    queryFn: () => apiFetch("/api/v1/documents?limit=100", documentsSchema),
  });
  const approvals = useQuery({
    queryKey: ["approvals"],
    queryFn: () => apiFetch("/api/v1/approvals", approvalsSchema),
    enabled: can("workflows.approve"),
  });

  async function run(action: () => Promise<unknown>, done: string) {
    setMessage("");
    try {
      await action();
      setMessage(done);
      await client.invalidateQueries({ queryKey: ["workflows"] });
      await client.invalidateQueries({ queryKey: ["approvals"] });
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Something went wrong");
    }
  }

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const input =
      task === "analytics"
        ? { dataset: form.get("dataset"), group_by: form.get("group_by") }
        : { document_ids: form.getAll("documents") };
    const external = form.get("external") === "on";
    const body = external
      ? {
          type: "report",
          input: {
            title: String(form.get("title") || "Report"),
            distribution: "external",
            sections: [{ type: task, input }],
          },
        }
      : { type: task, input };
    void run(() => apiFetch("/api/v1/workflows", z.unknown(), post(body)), "Started.");
  }

  return (
    <section className="max-w-4xl space-y-6 text-sm">
      <h1 className="text-xl font-semibold">Tasks</h1>

      <form onSubmit={start} className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1">
          Task
          <select value={task} onChange={(e) => setTask(e.target.value)} className={control}>
            {TASKS.filter(([id]) => id !== "analytics" || can("analytics.query")).map(
              ([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ),
            )}
          </select>
        </label>
        {task === "analytics" ? (
          <>
            <label className="flex flex-col gap-1">
              Data
              <select name="dataset" className={control}>
                <option value="sales">Sales</option>
                <option value="expenses">Expenses</option>
                <option value="headcount">Headcount</option>
              </select>
            </label>
            <label className="flex flex-col gap-1">
              Group by
              <select name="group_by" className={control}>
                <option value="month">Month</option>
                <option value="department">Department</option>
              </select>
            </label>
          </>
        ) : (
          <label className="flex flex-col gap-1">
            Documents{task === "compare" ? " (older first, pick two)" : ""}
            <select name="documents" multiple required className={`${control} h-32 w-72`}>
              {documents.data?.items
                .filter((d) => d.status === "published")
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.title}
                  </option>
                ))}
            </select>
          </label>
        )}
        <label className="flex items-center gap-2 py-2">
          <input type="checkbox" name="external" />
          For sharing outside the company (needs approval)
        </label>
        <button className="rounded-md border border-border bg-border px-4 py-2">Start</button>
      </form>

      <p role="status">{message}</p>

      {!!approvals.data?.length && (
        <div className="space-y-2">
          <h2 className="font-medium">Waiting for your approval</h2>
          {approvals.data.map((approval) => (
            <p key={approval.id} className="flex gap-3">
              <span>
                {approval.reason}, {new Date(approval.created_at).toLocaleString()}
              </span>
              {(["approve", "reject"] as const).map((decision) => (
                <button
                  key={decision}
                  type="button"
                  className="underline capitalize"
                  onClick={() =>
                    void run(
                      () =>
                        apiFetch(
                          `/api/v1/approvals/${approval.id}/decision`,
                          z.null(),
                          post({ decision }),
                        ),
                      "Decision recorded.",
                    )
                  }
                >
                  {decision}
                </button>
              ))}
            </p>
          ))}
        </div>
      )}

      <div className="space-y-4">
        {runs.data?.map((item) => (
          <details key={item.id} className="rounded-md border border-border p-3">
            <summary>
              {item.type.replace("_", " ")} · {item.status.replace("_", " ")} ·{" "}
              {new Date(item.created_at).toLocaleString()}
            </summary>
            <div className="mt-3 space-y-3">
              {item.error && <p className="text-red-600">{item.error}</p>}
              {item.status === "succeeded" && (
                <p className="flex gap-3">
                  {["docx", "xlsx", "md"].map((format) => (
                    <a
                      key={format}
                      className="underline"
                      href={`/backend/api/v1/workflows/${item.id}/export?format=${format}`}
                    >
                      Download {format.toUpperCase()}
                    </a>
                  ))}
                </p>
              )}
              {item.result?.sections.map((section, index) => (
                <Section key={index} section={section} />
              ))}
            </div>
          </details>
        ))}
      </div>
    </section>
  );
}
