"use client";

import { KeyRound } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { Panel } from "@/components/ui/kit";
import { apiFetch } from "@/lib/api";

const enrollSchema = z.object({ otpauth_uri: z.string(), recovery_codes: z.array(z.string()) });

/** The setup key inside an otpauth:// link, spaced in fours for typing into an app. */
export function setupKey(uri: string): string {
  const secret = /[?&]secret=([A-Z2-7]+)/i.exec(uri)?.[1] ?? "";
  return secret.replace(/(.{4})/g, "$1 ").trim();
}

const json = { "Content-Type": "application/json" };

/** Turn the authenticator-app second factor on or off. */
export function MfaPanel({ enabled }: { enabled: boolean }) {
  const client = useQueryClient();
  const [setup, setSetup] = useState<z.infer<typeof enrollSchema> | null>(null);
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function run(action: () => Promise<unknown>, done: string) {
    setError("");
    setMessage("");
    try {
      await action();
      setMessage(done);
      setCode("");
      await client.invalidateQueries({ queryKey: ["profile"] });
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Something went wrong");
    }
  }

  function start() {
    void run(async () => {
      setSetup(await apiFetch("/api/v1/auth/mfa/enroll", enrollSchema, { method: "POST" }));
    }, "");
  }

  function confirm(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      await apiFetch("/api/v1/auth/mfa/verify", z.unknown(), {
        method: "POST",
        headers: json,
        body: JSON.stringify({ code: code.trim() }),
      });
      setSetup(null);
    }, "Two-step sign-in is on. Keep your recovery codes somewhere safe.");
  }

  function disable(event: FormEvent) {
    event.preventDefault();
    void run(
      () =>
        apiFetch("/api/v1/auth/mfa/disable", z.unknown(), {
          method: "POST",
          headers: json,
          body: JSON.stringify({ code: code.trim() }),
        }),
      "Two-step sign-in is off.",
    );
  }

  const codeInput = (
    <input
      aria-label="Code from your authenticator app"
      inputMode="numeric"
      autoComplete="one-time-code"
      pattern="[0-9]{6}"
      maxLength={6}
      required
      value={code}
      onChange={(event) => setCode(event.target.value)}
      placeholder="123456"
      className="input w-32 font-mono tracking-widest"
    />
  );

  return (
    <Panel title="Two-step sign-in" icon={KeyRound}>
      <div className="space-y-3">
        <p className="text-muted">
          {enabled
            ? "On: signing in asks for a code from your authenticator app."
            : "Off: add a code from an authenticator app to every sign-in."}
        </p>
        {!enabled && !setup && (
          <button type="button" onClick={start} className="btn-primary">
            Set up
          </button>
        )}
        {setup && (
          <form onSubmit={confirm} className="space-y-3">
            <p>
              In your authenticator app, add an account with this key, or{" "}
              <a href={setup.otpauth_uri} className="link">
                open it in the app
              </a>
              :
            </p>
            <p className="rounded-xl border border-border bg-surface-strong p-3 font-mono text-sm break-all select-all">
              {setupKey(setup.otpauth_uri)}
            </p>
            <div>
              <p className="text-xs text-muted">
                Recovery codes: each works once if you lose the app. They are not shown again.
              </p>
              <ul className="mt-1 grid grid-cols-2 gap-1 font-mono text-xs">
                {setup.recovery_codes.map((recovery) => (
                  <li key={recovery}>{recovery}</li>
                ))}
              </ul>
            </div>
            <p className="flex items-center gap-2">
              {codeInput}
              <button className="btn-primary">Turn on</button>
            </p>
          </form>
        )}
        {enabled && (
          <form onSubmit={disable} className="flex flex-wrap items-center gap-2">
            {codeInput}
            <button className="btn-danger">Turn off</button>
          </form>
        )}
        {message && (
          <p role="status" className="text-success">
            {message}
          </p>
        )}
        {error && (
          <p role="alert" className="text-danger">
            {error}
          </p>
        )}
      </div>
    </Panel>
  );
}
