"use client";

import { motion } from "motion/react";
import {
  BarChart3,
  Check,
  ChevronRight,
  Download,
  FileDiff,
  ListChecks,
  ListTree,
  Play,
  ScanSearch,
  ShieldAlert,
  X,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { EmptyState, Notice, PageHeader, Panel, Skeleton, StatusBadge } from "@/components/ui/kit";
import { ease } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";
import { useCan } from "@/lib/permissions";
import { LiquidButton } from "@/components/ui/liquid";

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
const ICONS: Record<string, typeof FileDiff> = {
  compare: FileDiff,
  summarize: ListTree,
  contradiction_check: ScanSearch,
  analytics: BarChart3,
  report: ListChecks,
};
const control = "input";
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
    <div className="table-wrap rounded-xl border border-border">
      <table className="data-table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column}>
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {lists.map((row, index) => (
            <tr key={index}>
              {columns.map((column) => (
                <td key={column}>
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
    <section className="text-sm">
      <PageHeader
        icon={ListChecks}
        title="Tasks"
        subtitle="Compare, summarize and cross-check documents. Every result quotes its source."
      />

      <Panel title="Start a task" icon={Play} className="mb-6">
        <div className="mb-5 grid gap-2 sm:grid-cols-2 lg:grid-cols-4" role="presentation">
          {TASKS.filter(([id]) => id !== "analytics" || can("analytics.query")).map(([id, label]) => {
            const Icon = ICONS[id];
            return (
              <motion.button
                key={id}
                type="button"
                tabIndex={-1}
                aria-hidden
                whileHover={{ y: -2 }}
                whileTap={{ scale: 0.98 }}
                onClick={() => setTask(id)}
                className={`relative flex items-center gap-3 rounded-xl border p-3 text-left transition ${
                  task === id ? "border-primary/50 text-foreground" : "border-border text-muted hover:text-foreground"
                }`}
              >
                {task === id && (
                  <motion.span
                    layoutId="task-active"
                    className="absolute inset-0 rounded-xl bg-primary/10"
                    transition={{ type: "spring", stiffness: 380, damping: 32 }}
                  />
                )}
                <Icon className="relative size-4 shrink-0 text-accent" />
                <span className="relative">{label}</span>
              </motion.button>
            );
          })}
        </div>
        <form onSubmit={start} className="flex flex-wrap items-start gap-4">
          <label className="label">
            Task
            <select value={task} onChange={(e) => setTask(e.target.value)} className={`${control} w-60`}>
              {TASKS.filter(([id]) => id !== "analytics" || can("analytics.query")).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          {task === "analytics" ? (
            <>
              <label className="label">
                Data
                <select name="dataset" className={`${control} w-40`}>
                  <option value="sales">Sales</option>
                  <option value="expenses">Expenses</option>
                  <option value="headcount">Headcount</option>
                </select>
              </label>
              <label className="label">
                Group by
                <select name="group_by" className={`${control} w-40`}>
                  <option value="month">Month</option>
                  <option value="department">Department</option>
                </select>
              </label>
            </>
          ) : (
            <label className="label min-w-64 flex-1">
              Documents{task === "compare" ? " (older first, pick two)" : ""}
              <select name="documents" multiple required className={`${control} h-32`}>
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
          <div className="flex basis-full flex-wrap items-center justify-between gap-3">
            <label className="flex cursor-pointer items-center gap-2.5 py-2 text-muted">
              <input type="checkbox" name="external" className="size-4 accent-[var(--primary)]" />
              For sharing outside the company (needs approval)
            </label>
            <LiquidButton>
              <Play className="size-4" aria-hidden />
              Start
            </LiquidButton>
          </div>
        </form>
      </Panel>

      <div className="mb-4">
        <Notice message={message} />
      </div>

      {!!approvals.data?.length && (
        <Panel title="Waiting for your approval" icon={ShieldAlert} className="mb-6 border-warning/30">
          <ul className="space-y-2">
            {approvals.data.map((approval) => (
              <li key={approval.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-tint/[0.02] p-3">
                <span>
                  {approval.reason}
                  <span className="block text-xs text-muted">{new Date(approval.created_at).toLocaleString()}</span>
                </span>
                <span className="flex gap-2">
                  {(["approve", "reject"] as const).map((decision) => (
                    <button
                      key={decision}
                      type="button"
                      className={`${decision === "approve" ? "btn-primary" : "btn-danger"} px-3 py-1.5 text-xs capitalize`}
                      onClick={() =>
                        void run(
                          () => apiFetch(`/api/v1/approvals/${approval.id}/decision`, z.null(), post({ decision })),
                          "Decision recorded.",
                        )
                      }
                    >
                      {decision === "approve" ? <Check className="size-3.5" aria-hidden /> : <X className="size-3.5" aria-hidden />}
                      {decision}
                    </button>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      <h2 className="mb-3 text-xs font-medium tracking-wider text-muted uppercase">History</h2>
      {runs.isPending && <Skeleton rows={3} />}
      {runs.data?.length === 0 && (
        <EmptyState icon={ListChecks} title="No tasks yet." hint="Start one above. Results stay here, ready to export." />
      )}
      <div className="space-y-3">
        {runs.data?.map((entry, index) => {
          const Icon = ICONS[entry.type] ?? ListChecks;
          return (
            <motion.details
              key={entry.id}
              initial={{ opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: Math.min(index, 8) * 0.05, duration: 0.4, ease }}
              className="card group overflow-hidden"
            >
              <summary className="flex cursor-pointer list-none items-center gap-3 p-4 transition hover:bg-tint/[0.03] [&::-webkit-details-marker]:hidden">
                <ChevronRight className="size-4 shrink-0 text-muted transition-transform group-open:rotate-90" aria-hidden />
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-tint/5">
                  <Icon className="size-4 text-accent" aria-hidden />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block font-medium capitalize">{entry.type.replace("_", " ")}</span>
                  <span className="block text-xs text-muted">{new Date(entry.created_at).toLocaleString()}</span>
                </span>
                <span className="sr-only"> · {entry.status.replace("_", " ")}</span>
                <StatusBadge status={entry.status} />
              </summary>
              <div className="space-y-4 border-t border-border p-4">
                {entry.error && <p className="text-danger">{entry.error}</p>}
                {entry.status === "succeeded" && (
                  <p className="flex flex-wrap gap-2">
                    {["docx", "xlsx", "md"].map((format) => (
                      <a
                        key={format}
                        className="btn-ghost px-3 py-1.5 text-xs"
                        href={`/backend/api/v1/workflows/${entry.id}/export?format=${format}`}
                      >
                        <Download className="size-3.5" aria-hidden />
                        Download {format.toUpperCase()}
                      </a>
                    ))}
                  </p>
                )}
                {entry.result?.sections.map((section, sectionIndex) => (
                  <Section key={sectionIndex} section={section} />
                ))}
              </div>
            </motion.details>
          );
        })}
      </div>
    </section>
  );
}
