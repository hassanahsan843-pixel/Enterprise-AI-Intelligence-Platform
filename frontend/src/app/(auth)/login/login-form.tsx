"use client";

import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, KeyRound, Loader2, ShieldCheck } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { AuthFrame } from "@/components/layout/auth-frame";
import { apiFetch } from "@/lib/api";
import { enrollSchema, loginSchema } from "@/lib/session";
import { LiquidButton } from "@/components/ui/liquid";

type Step = "password" | "verify" | "enroll";
type Enrollment = z.infer<typeof enrollSchema>;

const input = "input mt-1.5";
const label = "block text-xs font-medium tracking-wide text-muted";
const button = "btn-primary w-full py-3";
/** Going from the password to the second factor turns the form over. */
const swap = {
  initial: { opacity: 0, rotateY: -90 },
  animate: { opacity: 1, rotateY: 0 },
  exit: { opacity: 0, rotateY: 90 },
  transition: { duration: 0.3 },
  style: { transformPerspective: 1200 },
};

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

  const heading =
    step === "password" ? "Welcome back" : step === "verify" ? "Verify it's you" : "Secure your account";
  const intro =
    step === "password"
      ? "Sign in to your organization's workspace."
      : step === "verify"
        ? "Enter the code from your authenticator app."
        : "Add a second factor before you continue.";

  return (
    <AuthFrame>
      <div className="space-y-6">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight">{heading}</h1>
          <p className="mt-1 text-sm text-muted">{intro}</p>
        </div>
        {error && (
          <p role="alert" className="rounded-xl border border-danger/30 bg-danger/10 px-3.5 py-2.5 text-sm text-danger">
            {error}
          </p>
        )}

        <AnimatePresence mode="wait" initial={false}>
          {step === "password" && (
            <motion.form key="password" {...swap} onSubmit={signIn} className="space-y-4">
              <label className={label}>
                Company
                <input name="tenant_slug" required autoComplete="organization" placeholder="acme" className={input} />
              </label>
              <label className={label}>
                Email
                <input name="email" type="email" required autoComplete="username" placeholder="you@company.com" className={input} />
              </label>
              <label className={label}>
                Password
                <input name="password" type="password" required autoComplete="current-password" placeholder="••••••••••••" className={input} />
              </label>
              <LiquidButton disabled={busy} className="w-full py-3">
                {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
                Sign in
                {!busy && <ArrowRight className="size-4" aria-hidden />}
              </LiquidButton>
              <div className="flex items-center gap-3 text-xs text-muted">
                <span className="h-px flex-1 bg-border" /> or <span className="h-px flex-1 bg-border" />
              </div>
              <a className="btn-ghost w-full" href="/backend/api/v1/auth/oidc/acme-keycloak/login">
                <KeyRound className="size-4" aria-hidden />
                Single sign-on (Acme)
              </a>
              <p className="text-center text-sm">
                <a className="link-muted" href="/reset-password">
                  Forgot password?
                </a>
              </p>
            </motion.form>
          )}

          {step === "enroll" && !enrollment && (
            <motion.div key="enroll" {...swap} className="space-y-4 text-sm">
              <div className="flex items-start gap-3 rounded-xl border border-border bg-tint/5 p-4">
                <ShieldCheck className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
                <p>Your account needs a second factor. You will need an authenticator app.</p>
              </div>
              <button type="button" disabled={busy} onClick={startEnrollment} className={button}>
                Set up authenticator
              </button>
            </motion.div>
          )}
        </AnimatePresence>

        {enrollment && (
          <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} className="space-y-3 text-sm">
            <p>
              Add this key to your authenticator app:{" "}
              <code className="rounded-md bg-tint/5 px-1.5 py-0.5 font-mono text-accent break-all">{secret}</code>
            </p>
            <p className="text-muted">Store these recovery codes somewhere safe. They are shown only once.</p>
            <ul className="grid grid-cols-2 gap-1.5 font-mono text-xs">
              {enrollment.recovery_codes.map((code) => (
                <li key={code} className="rounded-lg border border-border bg-tint/5 px-2 py-1.5 text-center">
                  {code}
                </li>
              ))}
            </ul>
          </motion.div>
        )}

        {(step === "verify" || enrollment) && (
          <motion.form initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} onSubmit={verify} className="space-y-4">
            <label className={label}>
              Code from your authenticator{step === "verify" && " (or a recovery code)"}
              <input
                name="code"
                required
                minLength={6}
                autoComplete="one-time-code"
                inputMode="text"
                className={`${input} text-center font-mono text-lg tracking-[0.4em]`}
              />
            </label>
            <button disabled={busy} className={button}>
              Verify
            </button>
          </motion.form>
        )}
      </div>
    </AuthFrame>
  );
}
