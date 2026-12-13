"use client";

import { AnimatePresence, motion } from "motion/react";
import type { LucideIcon } from "lucide-react";
import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { useLiquid } from "./liquid";
import type { ReactNode } from "react";

import { BlurText, ease } from "./motion";

/** Page title with an icon tile, animated heading and an optional line of context. */
export function PageHeader({
  icon: Icon,
  title,
  subtitle,
  actions,
}: {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  actions?: ReactNode;
}) {
  return (
    <header className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div className="flex items-center gap-4">
        <motion.span
          initial={{ scale: 0.6, opacity: 0, rotate: -20 }}
          animate={{ scale: 1, opacity: 1, rotate: 0 }}
          transition={{ type: "spring", stiffness: 260, damping: 18 }}
          className="relative grid size-12 place-items-center rounded-2xl"
          style={{ background: "linear-gradient(135deg, rgb(124 92 255 / 0.25), rgb(34 211 238 / 0.15))" }}
        >
          <span className="absolute inset-0 rounded-2xl border border-white/10" />
          <Icon className="size-5 text-white" aria-hidden />
        </motion.span>
        <div>
          <h1 className="text-2xl font-semibold tracking-tight md:text-3xl">
            <BlurText text={title} />
          </h1>
          {subtitle && (
            <motion.p
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: 0.25, duration: 0.6 }}
              className="mt-1 text-sm text-muted"
            >
              {subtitle}
            </motion.p>
          )}
        </div>
      </div>
      {actions}
    </header>
  );
}

const TONES = {
  success: { icon: CheckCircle2, className: "border-success/30 bg-success/10 text-success" },
  error: { icon: AlertTriangle, className: "border-danger/30 bg-danger/10 text-danger" },
  info: { icon: Info, className: "border-accent/30 bg-accent/10 text-accent" },
} as const;

/** A status line that slides in and out. Keeps role="status" so assistive tech hears it. */
export function Notice({ message, tone }: { message: string; tone?: keyof typeof TONES }) {
  const guess: keyof typeof TONES =
    tone ?? (/(saved|started|uploaded|deleted|recorded|sent|signed)/i.test(message) ? "success" : "error");
  const { icon: Icon, className } = TONES[guess];
  return (
    <div role="status" aria-live="polite">
      <AnimatePresence mode="wait">
        {message && (
          <motion.p
            key={message}
            initial={{ opacity: 0, y: -8, height: 0 }}
            animate={{ opacity: 1, y: 0, height: "auto" }}
            exit={{ opacity: 0, y: -8, height: 0 }}
            transition={{ duration: 0.3, ease }}
            className={`flex items-center gap-2 rounded-xl border px-3.5 py-2.5 text-sm ${className}`}
          >
            <Icon className="size-4 shrink-0" aria-hidden />
            {message}
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
}

const STATUS: Record<string, string> = {
  published: "success",
  succeeded: "success",
  ok: "success",
  failed: "danger",
  rejected: "danger",
  cancelled: "muted",
  deleted: "muted",
  waiting_approval: "warning",
  updating: "accent",
};

/** A pill with a coloured dot; anything still in progress pulses. */
export function StatusBadge({ status }: { status: string }) {
  const tone = STATUS[status] ?? "accent";
  const busy = !STATUS[status] || status === "updating";
  const color = {
    success: "var(--success)",
    danger: "var(--danger)",
    muted: "var(--muted)",
    warning: "var(--warning)",
    accent: "var(--accent)",
  }[tone];
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize"
      style={{ color, borderColor: `color-mix(in srgb, ${color} 30%, transparent)`, background: `color-mix(in srgb, ${color} 10%, transparent)` }}
    >
      <span className="relative flex size-1.5">
        {busy && (
          <span
            className="absolute inline-flex size-full rounded-full"
            style={{ background: color, animation: "ping-soft 1.4s cubic-bezier(0,0,0.2,1) infinite" }}
          />
        )}
        <span className="relative inline-flex size-1.5 rounded-full" style={{ background: color }} />
      </span>
      {status.replaceAll("_", " ")}
    </span>
  );
}

/** Placeholder shown when a list is empty. */
export function EmptyState({ icon: Icon, title, hint }: { icon: LucideIcon; title: string; hint?: string }) {
  return (
    <motion.div
      initial={{ opacity: 0, scale: 0.97 }}
      animate={{ opacity: 1, scale: 1 }}
      transition={{ duration: 0.5, ease }}
      className="card flex flex-col items-center gap-3 px-6 py-12 text-center"
    >
      <span className="grid size-12 place-items-center rounded-2xl bg-white/5" style={{ animation: "float 5s ease-in-out infinite" }}>
        <Icon className="size-5 text-muted" aria-hidden />
      </span>
      <p className="text-sm font-medium">{title}</p>
      {hint && <p className="max-w-sm text-sm text-muted">{hint}</p>}
    </motion.div>
  );
}

/** Rows of shimmering bars while something loads. */
export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-hidden>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="skeleton h-14" style={{ opacity: 1 - index * 0.2 }} />
      ))}
    </div>
  );
}

/** A section of a page inside a glass card, with an optional title row. */
export function Panel({
  title,
  icon: Icon,
  children,
  className = "",
}: {
  title?: string;
  icon?: LucideIcon;
  children: ReactNode;
  className?: string;
}) {
  const liquid = useLiquid({ strength: 14 });
  return (
    <section {...liquid.handlers} className={`card liquid p-5 md:p-6 ${className}`}>
      {liquid.layer}
      {title && (
        <h2 className="mb-4 flex items-center gap-2 text-sm font-semibold tracking-tight">
          {Icon && <Icon className="size-4 text-accent" aria-hidden />}
          {title}
        </h2>
      )}
      {children}
    </section>
  );
}
