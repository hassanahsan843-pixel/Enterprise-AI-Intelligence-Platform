"use client";

import { motion } from "motion/react";
import type { LucideIcon } from "lucide-react";
import {
  Activity,
  Ban,
  CircleDollarSign,
  FileCheck2,
  Gauge,
  LayoutDashboard,
  MessageCircleQuestion,
  TriangleAlert,
  Users,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { PageHeader, Panel, Skeleton } from "@/components/ui/kit";
import { CountUp, SpotlightCard, Stagger, ease, item } from "@/components/ui/motion";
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

function Tile({
  label,
  value,
  icon: Icon,
  format,
  tone = "var(--accent)",
}: {
  label: string;
  value: number | null;
  icon: LucideIcon;
  format?: (n: number) => string;
  tone?: string;
}) {
  return (
    <motion.div variants={item}>
      <SpotlightCard className="h-full p-5">
        <div className="flex items-start justify-between gap-3">
          <p className="text-xs text-muted">{label}</p>
          <span className="grid size-8 place-items-center rounded-lg" style={{ background: `color-mix(in srgb, ${tone} 14%, transparent)` }}>
            <Icon className="size-4" style={{ color: tone }} aria-hidden />
          </span>
        </div>
        <p className="mt-3 text-3xl font-semibold tracking-tight tabular-nums">
          {value === null ? "—" : <CountUp value={value} format={format} />}
        </p>
      </SpotlightCard>
    </motion.div>
  );
}

const BAR_COLORS = ["#8b6bff", "#4f8cff", "#22d3ee", "#34d399", "#fbbf24", "#f87171"];

function Breakdown({ title, values }: { title: string; values: Record<string, number> }) {
  const total = sum(values) || 1;
  const entries = Object.entries(values).sort((a, b) => b[1] - a[1]);
  return (
    <Panel title={title}>
      {entries.length === 0 && <p className="text-muted">Nothing yet.</p>}
      <dl className="space-y-3">
        {entries.map(([name, value], index) => (
          <div key={name}>
            <div className="mb-1 flex justify-between text-xs">
              <dt className="capitalize">{name.replaceAll("_", " ")}</dt>
              <dd className="text-muted tabular-nums">{value}</dd>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-white/5" aria-hidden>
              <motion.div
                className="h-full rounded-full"
                style={{ background: BAR_COLORS[index % BAR_COLORS.length] }}
                initial={{ width: 0 }}
                whileInView={{ width: `${(100 * value) / total}%` }}
                viewport={{ once: true }}
                transition={{ duration: 1, delay: 0.1 + index * 0.08, ease }}
              />
            </div>
          </div>
        ))}
      </dl>
    </Panel>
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
      <PageHeader icon={LayoutDashboard} title="Overview" subtitle="Usage, quality and cost across your organization." />
      {overview.error && <p className="text-danger">{overview.error.message}</p>}
      {overview.isPending && can("audit.view") && <Skeleton rows={2} />}
      {data && (
        <Stagger className="grid grid-cols-2 gap-4 lg:grid-cols-4" onScroll={false}>
          <Tile label="Active users" value={data.active_users} icon={Users} />
          <Tile label="Questions, 24 h" value={data.questions_24h} icon={MessageCircleQuestion} tone="#8b6bff" />
          <Tile
            label="Declined to answer, 30 d"
            value={answers ? (100 * (data.answers_30d.abstained ?? 0)) / answers : null}
            format={(n) => `${Math.round(n)}%`}
            icon={Ban}
            tone="var(--warning)"
          />
          <Tile
            label="95th percentile answer time"
            value={data.p95_latency_ms_30d ? data.p95_latency_ms_30d / 1000 : null}
            format={(n) => `${n.toFixed(1)} s`}
            icon={Gauge}
            tone="#4f8cff"
          />
          <Tile label="Published documents" value={data.documents.published ?? 0} icon={FileCheck2} tone="var(--success)" />
          <Tile label="Failed jobs, 24 h" value={data.failed_jobs_24h} icon={TriangleAlert} tone="var(--danger)" />
          <Tile label="Denied actions, 24 h" value={data.denied_events_24h} icon={Activity} tone="var(--warning)" />
          {cost.data && (
            <Tile
              label="Cost this month"
              value={cost.data.values.month.cost_usd}
              format={(n) => `$${n.toFixed(2)}`}
              icon={CircleDollarSign}
              tone="var(--success)"
            />
          )}
        </Stagger>
      )}
      {quality.data && (
        <div className="grid gap-4 md:grid-cols-3">
          <Breakdown title="Answer confidence" values={quality.data.values.confidence} />
          <Breakdown title="Why answers were declined" values={quality.data.values.abstention_reasons} />
          <Breakdown title="Feedback" values={quality.data.values.feedback} />
        </div>
      )}
      {cost.data && cost.data.values.by_model.length > 0 && (
        <Panel title="Cost by model" icon={CircleDollarSign}>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Input tokens</th>
                  <th>Output tokens</th>
                  <th>Cost</th>
                </tr>
              </thead>
              <tbody>
                {cost.data.values.by_model.map((row) => (
                  <tr key={row.model}>
                    <td className="font-mono text-xs">{row.model}</td>
                    <td className="tabular-nums">{row.input_tokens.toLocaleString()}</td>
                    <td className="tabular-nums">{row.output_tokens.toLocaleString()}</td>
                    <td className="tabular-nums">${row.cost_usd.toFixed(4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </div>
  );
}
