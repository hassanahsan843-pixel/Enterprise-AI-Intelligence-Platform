"use client";

import { LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch, ApiError } from "@/lib/api";
import { fetchMe } from "@/lib/session";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : (parts[0] ?? "?").slice(0, 2)).toUpperCase();
}

/** Shows who is signed in and sends everyone else to the login page. */
export function UserMenu() {
  const router = useRouter();
  const client = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false });
  const signedOut = error instanceof ApiError && error.status === 401;
  const pending = data && data.mfa_state !== "ok";

  // The server enforces access; this redirect is only for convenience.
  useEffect(() => {
    if (signedOut) router.replace("/login");
    else if (pending) router.replace(`/login?mfa=${data.mfa_state}`);
  }, [signedOut, pending, data, router]);

  async function signOut() {
    await apiFetch("/api/v1/auth/logout", z.null(), { method: "POST" });
    client.clear();
    router.replace("/login");
  }

  if (!data) return <div className="skeleton h-14" aria-hidden />;
  return (
    <div className="card flex items-center gap-3 rounded-xl p-2.5">
      <span
        aria-hidden
        className="grid size-9 shrink-0 place-items-center rounded-lg text-xs font-semibold text-white"
        style={{ background: "var(--primary)" }}
      >
        {initials(data.display_name)}
      </span>
      <div className="min-w-0 flex-1 text-sm">
        <p className="truncate font-medium">{data.display_name}</p>
        <p className="truncate text-xs text-muted">{data.email}</p>
      </div>
      <button
        type="button"
        onClick={signOut}
        aria-label="Sign out"
        title="Sign out"
        className="grid size-8 place-items-center rounded-lg text-muted transition hover:bg-tint/10 hover:text-foreground"
      >
        <LogOut className="size-4" />
      </button>
    </div>
  );
}
