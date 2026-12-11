"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { z } from "zod";

import { apiFetch } from "@/lib/api";

const input = "w-full rounded-md border border-border bg-transparent px-3 py-2";
const button = "w-full rounded-md border border-border bg-border px-3 py-2 font-medium";

export default function Page() {
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("");

  // The token arrives in the URL fragment, which never reaches a server log.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- only known in the browser
    setToken(new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    const path = token ? "reset" : "forgot";
    try {
      await apiFetch(`/api/v1/auth/password/${path}`, z.null(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(token ? { token, ...form } : form),
      });
      setMessage(
        token
          ? "Password saved. You can sign in now."
          : "If that account exists, we have emailed a link.",
      );
    } catch (cause) {
      setMessage(cause instanceof Error ? cause.message : "Something went wrong");
    }
  }

  return (
    <main className="mx-auto mt-24 w-full max-w-sm space-y-4 p-4">
      <h1 className="text-xl font-semibold">{token ? "Choose a password" : "Reset password"}</h1>
      <p role="status" className="text-sm">
        {message}
      </p>
      <form onSubmit={submit} className="space-y-3">
        {token ? (
          <label className="block text-sm">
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
            <label className="block text-sm">
              Company
              <input name="tenant_slug" required className={input} />
            </label>
            <label className="block text-sm">
              Email
              <input name="email" type="email" required className={input} />
            </label>
          </>
        )}
        <button className={button}>{token ? "Save password" : "Send link"}</button>
      </form>
      <Link href="/login" className="text-sm underline">
        Back to sign in
      </Link>
    </main>
  );
}
