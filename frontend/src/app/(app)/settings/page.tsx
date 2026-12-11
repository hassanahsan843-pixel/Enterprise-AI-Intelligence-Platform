"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";

const profileSchema = z.object({
  display_name: z.string(),
  email: z.string(),
  roles: z.array(z.string()),
  clearance_level: z.number(),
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
    <section className="max-w-3xl space-y-6 text-sm">
      <h1 className="text-xl font-semibold">Settings</h1>
      {profile.data && (
        <dl className="grid grid-cols-[10rem_1fr] gap-1">
          <dt className="text-muted">Name</dt>
          <dd>{profile.data.display_name}</dd>
          <dt className="text-muted">Email</dt>
          <dd>{profile.data.email}</dd>
          <dt className="text-muted">Roles</dt>
          <dd>{profile.data.roles.join(", ")}</dd>
          <dt className="text-muted">Clearance</dt>
          <dd>{LEVELS[profile.data.clearance_level]}</dd>
        </dl>
      )}
      <div>
        <h2 className="mb-2 font-medium">Signed-in devices</h2>
        <ul className="space-y-2">
          {sessions.data?.map((session) => (
            <li key={session.id} className="flex justify-between gap-4 border-b border-border pb-2">
              <span className="min-w-0">
                <span className="block truncate">{session.user_agent ?? "Unknown device"}</span>
                <span className="text-muted">
                  {session.ip} · {new Date(session.last_seen_at).toLocaleString()}
                </span>
              </span>
              {session.current ? (
                <span className="text-muted">This device</span>
              ) : (
                <button type="button" onClick={() => void revoke(session.id)} className="underline">
                  Sign out
                </button>
              )}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
