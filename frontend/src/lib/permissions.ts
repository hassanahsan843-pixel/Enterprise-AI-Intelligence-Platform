"use client";

import { useQuery } from "@tanstack/react-query";

import { fetchMe } from "@/lib/session";

/** Hides controls the user cannot use. The server enforces access; this is only convenience. */
export function useCan() {
  const me = useQuery({ queryKey: ["me"], queryFn: fetchMe, retry: false });
  return {
    permissions: me.data?.permissions ?? [],
    roles: me.data?.roles ?? [],
    can: (permission: string) => me.data?.permissions.includes(permission) ?? false,
  };
}
