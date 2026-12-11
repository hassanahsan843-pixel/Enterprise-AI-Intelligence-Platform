"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { apiFetch } from "@/lib/api";
import { enrollSchema, loginSchema } from "@/lib/session";

type Step = "password" | "verify" | "enroll";
type Enrollment = z.infer<typeof enrollSchema>;

const input = "w-full rounded-md border border-border bg-transparent px-3 py-2";
const button = "w-full rounded-md border border-border bg-border px-3 py-2 font-medium";

const post = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export function LoginForm() {
  const router = useRouter();
  const client = useQueryClient();
  const requested = useSearchParams().get("mfa");
  const [step, setStep] = useState<Step>(
    requested === "verify" || requested === "enroll" ? requested : "password",
  );
  const [enrollment, setEnrollment] = useState<Enrollment | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function finish() {
    client.clear();
    router.replace("/chat");
  }

  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    void run(async () => {
      const result = await apiFetch("/api/v1/auth/login", loginSchema, post(form));
      if (result.mfa_state === "ok") finish();
      else setStep(result.mfa_state);
    });
  }

  function startEnrollment() {
    void run(async () => {
      setEnrollment(await apiFetch("/api/v1/auth/mfa/enroll", enrollSchema, { method: "POST" }));
    });
  }

  function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const code = String(new FormData(event.currentTarget).get("code")).trim();
    void run(async () => {
      await apiFetch("/api/v1/auth/mfa/verify", loginSchema, post({ code }));
      finish();
    });
  }

  const secret = enrollment ? new URL(enrollment.otpauth_uri).searchParams.get("secret") : null;

  return (
    <main className="mx-auto mt-24 w-full max-w-sm space-y-4 p-4">
      <h1 className="text-xl font-semibold">Sign in</h1>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}

      {step === "password" && (
        <form onSubmit={signIn} className="space-y-3">
          <label className="block text-sm">
            Company
            <input name="tenant_slug" required autoComplete="organization" className={input} />
          </label>
          <label className="block text-sm">
            Email
            <input name="email" type="email" required autoComplete="username" className={input} />
          </label>
          <label className="block text-sm">
            Password
            <input
              name="password"
              type="password"
              required
              autoComplete="current-password"
              className={input}
            />
          </label>
          <button disabled={busy} className={button}>
            Sign in
          </button>
          <p className="text-sm text-muted">
            <a className="underline" href="/reset-password">
              Forgot password?
            </a>
            {" · "}
            <a className="underline" href="/backend/api/v1/auth/oidc/acme-keycloak/login">
              Single sign-on (Acme)
            </a>
          </p>
        </form>
      )}

      {step === "enroll" && !enrollment && (
        <div className="space-y-3 text-sm">
          <p>Your account needs a second factor. You will need an authenticator app.</p>
          <button type="button" disabled={busy} onClick={startEnrollment} className={button}>
            Set up authenticator
          </button>
        </div>
      )}

      {enrollment && (
        <div className="space-y-2 text-sm">
          <p>
            Add this key to your authenticator app: <code className="break-all">{secret}</code>
          </p>
          <p>Store these recovery codes somewhere safe. They are shown only once.</p>
          <ul className="grid grid-cols-2 gap-1 font-mono">
            {enrollment.recovery_codes.map((code) => (
              <li key={code}>{code}</li>
            ))}
          </ul>
        </div>
      )}

      {(step === "verify" || enrollment) && (
        <form onSubmit={verify} className="space-y-3">
          <label className="block text-sm">
            Code from your authenticator{step === "verify" && " (or a recovery code)"}
            <input
              name="code"
              required
              minLength={6}
              autoComplete="one-time-code"
              className={input}
            />
          </label>
          <button disabled={busy} className={button}>
            Verify
          </button>
        </form>
      )}
    </main>
  );
}
