"use client";

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { Notice, Panel } from "@/components/ui/kit";
import { apiFetch } from "@/lib/api";
import { useCan } from "@/lib/permissions";

const settingsSchema = z.object({ values: z.record(z.string(), z.unknown()) });
const quotaSchema = z.record(z.string(), z.number().nullable());

const QUOTAS: [string, string][] = [
  ["monthly_token_limit", "Monthly token limit"],
  ["monthly_cost_limit_usd", "Monthly cost limit (USD)"],
  ["storage_limit_gb", "Storage limit (GB)"],
  ["max_users", "Maximum users"],
  ["max_docs", "Maximum documents"],
  ["requests_per_minute", "Requests per minute"],
];
const control = "input";
const button = "btn-primary";

export function Settings() {
  const client = useQueryClient();
  const [message, setMessage] = useState("");
  // Quotas limit the organization, so only the platform's administrator may change them.
  const mayEditQuotas = useCan().roles.includes("platform_admin");
  const settings = useQuery({
    queryKey: ["admin", "settings"],
    queryFn: () => apiFetch("/api/v1/admin/settings", settingsSchema),
  });
  const quotas = useQuery({
    queryKey: ["admin", "quotas"],
    queryFn: () => apiFetch("/api/v1/admin/quotas", quotaSchema),
  });

  async function patch(path: string, payload: () => unknown) {
    setMessage("");
    try {
      await apiFetch(path, z.unknown(), {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload()),
      });
      setMessage("Saved.");
      await client.invalidateQueries({ queryKey: ["admin"] });
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Something went wrong");
    }
  }

  function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const raw = String(new FormData(event.currentTarget).get("values"));
    void patch("/api/v1/admin/settings", () => ({ values: JSON.parse(raw) as unknown }));
  }

  function saveQuotas(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void patch("/api/v1/admin/quotas", () =>
      Object.fromEntries(
        QUOTAS.map(([key]) => [key, form.get(key) === "" ? null : Number(form.get(key))]),
      ),
    );
  }

  return (
    <div className="max-w-3xl space-y-6 text-sm">
      <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
      <Notice message={message} />

      {settings.data && (
        <Panel>
        <form onSubmit={saveSettings} className="space-y-3">
          <h2 className="font-semibold">Organization settings (JSON)</h2>
          <p className="text-muted">
            Keys include external_llm, pii_policy and glossary. Setting external_llm to
            {' {"allowed": false} '}keeps all content on local models.
          </p>
          <textarea
            name="values"
            aria-label="Organization settings"
            rows={10}
            defaultValue={JSON.stringify(settings.data.values, null, 2)}
            className={`${control} w-full font-mono text-xs`}
          />
          <button className={button}>Save settings</button>
        </form>
        </Panel>
      )}

      {quotas.data && (
        <Panel>
        <form onSubmit={saveQuotas} className="space-y-3">
          <h2 className="font-semibold">Quotas (empty means no limit)</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            {QUOTAS.map(([key, label]) => (
              <label key={key} className="label">
                {label}
                <input
                  name={key}
                  type="number"
                  min={0}
                  readOnly={!mayEditQuotas}
                  step="any"
                  defaultValue={quotas.data[key] ?? ""}
                  className={control}
                />
              </label>
            ))}
          </div>
          {mayEditQuotas ? (
            <button className={button}>Save quotas</button>
          ) : (
            <p className="text-muted">Only the platform administrator can change quotas.</p>
          )}
        </form>
        </Panel>
      )}
    </div>
  );
}
