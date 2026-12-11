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
  const dot = isPending ? "bg-gray-400" : isSuccess ? "bg-green-500" : "bg-red-500";

  return (
    <p role="status" className="flex items-center gap-2 text-sm text-muted">
      <span aria-hidden className={`size-2 rounded-full ${dot}`} />
      {label}
    </p>
  );
}
