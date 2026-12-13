"use client";

import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";

const healthSchema = z.object({ status: z.literal("ok") });

export function ApiStatus() {
  const { isSuccess, isPending } = useQuery({
    queryKey: ["healthz"],
    queryFn: () => apiFetch("/healthz", healthSchema),
    refetchInterval: 15_000,
  });
  const label = isPending ? "Checking API…" : isSuccess ? "API online" : "API unreachable";
  const color = isPending ? "var(--muted)" : isSuccess ? "var(--success)" : "var(--danger)";

  return (
    <p role="status" className="flex items-center gap-2 px-2 text-xs text-muted">
      <span aria-hidden className="relative flex size-2">
        <span
          className="absolute inline-flex size-full rounded-full"
          style={{ background: color, animation: "ping-soft 2s cubic-bezier(0,0,0.2,1) infinite" }}
        />
        <span className="relative inline-flex size-2 rounded-full" style={{ background: color }} />
      </span>
      {label}
    </p>
  );
}
