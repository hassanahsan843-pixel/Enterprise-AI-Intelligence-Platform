"use client";

import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";
import { useCan } from "@/lib/permissions";

const counts = z.record(z.string(), z.number());
const overviewSchema = z.object({
  values: z.object({
    active_users: z.number(),
    questions_24h: z.number(),
    answers_30d: counts,
    p95_latency_ms_30d: z.number().nullable(),
    documents: counts,
    failed_jobs_24h: z.number(),
    denied_events_24h: z.number(),
  }),
});
const costSchema = z.object({
  values: z.object({
    month: z.object({
      input_tokens: z.number(),
      output_tokens: z.number(),
      cost_usd: z.number(),
    }),
    by_model: z.array(
      z.object({
        model: z.string(),
        input_tokens: z.number(),
        output_tokens: z.number(),
        cost_usd: z.number(),
      }),
    ),
  }),
});
const qualitySchema = z.object({
  values: z.object({ confidence: counts, abstention_reasons: counts, feedback: counts }),
});

const sum = (values: Record<string, number>) => Object.values(values).reduce((a, b) => a + b, 0);

function Tile({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-md border border-border p-4">
      <p className="text-xs text-muted">{label}</p>
      <p className="text-2xl font-semibold">{value}</p>
    </div>
  );
}

function Breakdown({ title, values }: { title: string; values: Record<string, number> }) {
  return (
    <div>
      <h2 className="font-medium">{title}</h2>
      {Object.keys(values).length === 0 && <p className="text-muted">Nothing yet.</p>}
      <dl>
        {Object.entries(values).map(([name, value]) => (
          <div key={name} className="flex justify-between border-b border-border py-1">
            <dt>{name.replaceAll("_", " ")}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export default function Page() {
  const { can } = useCan();
  const overview = useQuery({
    queryKey: ["admin", "overview"],
    queryFn: () => apiFetch("/api/v1/admin/metrics/overview", overviewSchema),
    enabled: can("audit.view"),
  });
  const quality = useQuery({
    queryKey: ["admin", "quality"],
    queryFn: () => apiFetch("/api/v1/admin/metrics/quality", qualitySchema),
    enabled: can("audit.view"),
  });
  const cost = useQuery({
    queryKey: ["admin", "cost"],
    queryFn: () => apiFetch("/api/v1/admin/metrics/cost", costSchema),
    enabled: can("cost.view"),
  });
  const data = overview.data?.values;
  const answers = data ? sum(data.answers_30d) : 0;

  return (
    <div className="space-y-6 text-sm">
      <h1 className="text-xl font-semibold">Overview</h1>
      {overview.error && <p className="text-red-600">{overview.error.message}</p>}
      {data && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Tile label="Active users" value={data.active_users} />
          <Tile label="Questions, 24 h" value={data.questions_24h} />
          <Tile
            label="Declined to answer, 30 d"
            value={
              answers ? `${Math.round((100 * (data.answers_30d.abstained ?? 0)) / answers)}%` : "—"
            }
          />
          <Tile
            label="95th percentile answer time"
            value={
              data.p95_latency_ms_30d ? `${(data.p95_latency_ms_30d / 1000).toFixed(1)} s` : "—"
            }
          />
          <Tile label="Published documents" value={data.documents.published ?? 0} />
          <Tile label="Failed jobs, 24 h" value={data.failed_jobs_24h} />
          <Tile label="Denied actions, 24 h" value={data.denied_events_24h} />
          {cost.data && (
            <Tile label="Cost this month" value={`$${cost.data.values.month.cost_usd.toFixed(2)}`} />
          )}
        </div>
      )}
      {quality.data && (
        <div className="grid gap-6 md:grid-cols-3">
          <Breakdown title="Answer confidence" values={quality.data.values.confidence} />
          <Breakdown title="Why answers were declined" values={quality.data.values.abstention_reasons} />
          <Breakdown title="Feedback" values={quality.data.values.feedback} />
        </div>
      )}
      {cost.data && cost.data.values.by_model.length > 0 && (
        <table className="w-full max-w-2xl text-left">
          <thead>
            <tr className="border-b border-border">
              <th className="py-2">Model</th>
              <th>Input tokens</th>
              <th>Output tokens</th>
              <th>Cost</th>
            </tr>
          </thead>
          <tbody>
            {cost.data.values.by_model.map((row) => (
              <tr key={row.model} className="border-b border-border">
                <td className="py-2">{row.model}</td>
                <td>{row.input_tokens}</td>
                <td>{row.output_tokens}</td>
                <td>${row.cost_usd.toFixed(4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
