"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch, ApiError } from "@/lib/api";
import { fetchMe } from "@/lib/session";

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

  if (!data) return null;
  return (
    <div className="mb-3 text-sm">
      <p className="truncate font-medium">{data.display_name}</p>
      <p className="truncate text-muted">{data.email}</p>
      <button type="button" onClick={signOut} className="mt-1 underline">
        Sign out
      </button>
    </div>
  );
}
