"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { z } from "zod";

import { AuthFrame } from "@/components/layout/auth-frame";
import { Notice } from "@/components/ui/kit";
import { apiFetch } from "@/lib/api";

const input = "input mt-1.5";
const label = "block text-xs font-medium tracking-wide text-muted";

export default function Page() {
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  // The token arrives in the URL fragment, which never reaches a server log.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- only known in the browser
    setToken(new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    const path = token ? "reset" : "forgot";
    setBusy(true);
    try {
      await apiFetch(`/api/v1/auth/password/${path}`, z.null(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(token ? { token, ...form } : form),
      });
      setMessage(
        token
          ? "Password saved. You can sign in now."
          : "If that account exists, we have sent a link to it.",
      );
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthFrame>
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">
            {token ? "Choose a password" : "Reset password"}
          </h1>
          <p className="mt-1 text-sm text-muted">
            {token
              ? "Use at least 12 characters."
              : "We will email you a link to choose a new password."}
          </p>
        </div>
        <Notice message={message} />
        <form onSubmit={submit} className="space-y-4">
          {token ? (
            <label className={label}>
              New password (at least 12 characters)
              <input
                name="new_password"
                type="password"
                required
                minLength={12}
                autoComplete="new-password"
                className={input}
              />
            </label>
          ) : (
            <>
              <label className={label}>
                Company
                <input name="tenant_slug" required className={input} />
              </label>
              <label className={label}>
                Email
                <input name="email" type="email" required className={input} />
              </label>
            </>
          )}
          <button disabled={busy} className="btn-primary w-full py-3">
            {token ? "Save password" : "Send link"}
          </button>
        </form>
        <Link href="/login" className="link-muted inline-flex items-center gap-1.5 text-sm">
          <ArrowLeft className="size-4" aria-hidden />
          Back to sign in
        </Link>
      </div>
    </AuthFrame>
  );
}
