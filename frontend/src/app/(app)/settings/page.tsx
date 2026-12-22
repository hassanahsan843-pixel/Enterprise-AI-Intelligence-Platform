"use client";

import { motion } from "motion/react";
import { Laptop, Settings, ShieldCheck, UserRound } from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { MfaPanel } from "@/components/settings/mfa";
import { PageHeader, Panel, Skeleton } from "@/components/ui/kit";
import { Reveal, ease } from "@/components/ui/motion";
import { apiFetch } from "@/lib/api";

const profileSchema = z.object({
  display_name: z.string(),
  email: z.string(),
  roles: z.array(z.string()),
  clearance_level: z.number(),
  mfa_enabled: z.boolean().default(false),
});
const sessionsSchema = z.array(
  z.object({
    id: z.string(),
    user_agent: z.string().nullable(),
    ip: z.string().nullable(),
    last_seen_at: z.string(),
    current: z.boolean(),
  }),
);
const LEVELS = ["Public", "Internal", "Confidential", "Restricted"];

export default function Page() {
  const client = useQueryClient();
  const profile = useQuery({
    queryKey: ["profile"],
    queryFn: () => apiFetch("/api/v1/users/me", profileSchema),
  });
  const sessions = useQuery({
    queryKey: ["sessions"],
    queryFn: () => apiFetch("/api/v1/auth/sessions", sessionsSchema),
  });

  async function revoke(id: string) {
    await apiFetch(`/api/v1/auth/sessions/${id}`, z.null(), { method: "DELETE" });
    await client.invalidateQueries({ queryKey: ["sessions"] });
  }

  return (
    <section className="max-w-4xl text-sm">
      <PageHeader icon={Settings} title="Settings" subtitle="Your profile, two-step sign-in and the devices signed in to your account." />
      <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)]">
        <Reveal className="min-w-0">
          <Panel title="Profile" icon={UserRound}>
            {profile.isPending && <Skeleton rows={2} />}
            {profile.data && (
              <dl className="space-y-3">
                {[
                  ["Name", profile.data.display_name],
                  ["Email", profile.data.email],
                ].map(([term, value]) => (
                  <div key={term}>
                    <dt className="text-xs text-muted">{term}</dt>
                    <dd className="font-medium break-all">{value}</dd>
                  </div>
                ))}
                <div>
                  <dt className="text-xs text-muted">Roles</dt>
                  <dd className="mt-1 flex flex-wrap gap-1.5">
                    {profile.data.roles.map((role) => (
                      <span key={role} className="rounded-full border border-primary/30 bg-primary/10 px-2.5 py-0.5 text-xs">
                        {role.replaceAll("_", " ")}
                      </span>
                    ))}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Clearance</dt>
                  <dd className="mt-1 flex items-center gap-2 font-medium">
                    <ShieldCheck className="size-4 text-accent" aria-hidden />
                    {LEVELS[profile.data.clearance_level]}
                  </dd>
                  <div className="mt-2 flex gap-1" aria-hidden>
                    {LEVELS.map((level, index) => (
                      <motion.span
                        key={level}
                        initial={{ scaleX: 0 }}
                        animate={{ scaleX: 1 }}
                        transition={{ delay: 0.2 + index * 0.1, duration: 0.5, ease }}
                        className="h-1.5 flex-1 origin-left rounded-full"
                        style={{ background: index <= profile.data.clearance_level ? "var(--primary)" : "rgb(var(--tint) / 0.08)" }}
                      />
                    ))}
                  </div>
                </div>
              </dl>
            )}
          </Panel>
        </Reveal>
        <Reveal delay={0.1} className="min-w-0">
          <Panel title="Signed-in devices" icon={Laptop}>
            {sessions.isPending && <Skeleton rows={2} />}
            <ul className="space-y-2">
              {sessions.data?.map((session) => (
                <li key={session.id} className="flex items-center justify-between gap-4 rounded-xl border border-border bg-tint/[0.02] p-3">
                  <span className="flex min-w-0 items-center gap-3">
                    <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-tint/5">
                      <Laptop className="size-4 text-muted" aria-hidden />
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate" title={session.user_agent ?? undefined}>{session.user_agent ?? "Unknown device"}</span>
                      <span className="text-xs text-muted">
                        {session.ip} · {new Date(session.last_seen_at).toLocaleString()}
                      </span>
                    </span>
                  </span>
                  {session.current ? (
                    <span className="shrink-0 rounded-full border border-success/30 bg-success/10 px-2.5 py-0.5 text-xs text-success">
                      This device
                    </span>
                  ) : (
                    <button type="button" onClick={() => void revoke(session.id)} className="btn-danger shrink-0 px-3 py-1.5 text-xs">
                      Sign out
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </Panel>
        </Reveal>
        {profile.data && (
          <Reveal delay={0.2} className="min-w-0 md:col-span-2">
            <MfaPanel enabled={profile.data.mfa_enabled} />
          </Reveal>
        )}
      </div>
    </section>
  );
}
