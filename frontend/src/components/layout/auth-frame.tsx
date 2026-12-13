"use client";

import { motion } from "motion/react";
import { FileSearch, Lock, ShieldCheck, Sparkles } from "lucide-react";
import type { ReactNode } from "react";

import { Aurora, Logo } from "@/components/ui/background";
import { BlurText, ease } from "@/components/ui/motion";

const FEATURES = [
  { icon: ShieldCheck, title: "Permission-aware", text: "Answers only from documents you may read." },
  { icon: FileSearch, title: "Every claim cited", text: "Each sentence links to its source passage." },
  { icon: Lock, title: "Private by design", text: "Tenant isolation enforced in the database." },
];

/** The frame around the sign-in and password pages: a hero on the left, the form on the right. */
export function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <div className="relative grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <Aurora intense />
      <section className="relative hidden flex-col justify-between overflow-hidden p-12 lg:flex">
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease }}
          className="flex items-center gap-3"
        >
          <Logo size={40} />
          <span className="text-lg font-semibold tracking-tight">Enterprise AI</span>
        </motion.div>

        <div className="max-w-xl">
          <motion.p
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ delay: 0.1 }}
            className="mb-5 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/5 px-3 py-1 text-xs text-muted"
          >
            <Sparkles className="size-3.5 text-accent" aria-hidden />
            <span className="shiny-text">Grounded intelligence for your company</span>
          </motion.p>
          <h2 className="text-5xl leading-[1.05] font-semibold tracking-tight xl:text-6xl">
            <BlurText text="Ask your company" delay={0.15} />
            <br />
            <span className="text-gradient">
              <BlurText text="anything." delay={0.45} />
            </span>
          </h2>
          <motion.p
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.7, duration: 0.6, ease }}
            className="mt-5 max-w-md text-base text-muted"
          >
            Search, chat and run document tasks across policies, contracts and reports, with
            answers you can verify.
          </motion.p>

          <ul className="mt-10 grid gap-3">
            {FEATURES.map(({ icon: Icon, title, text }, index) => (
              <motion.li
                key={title}
                initial={{ opacity: 0, x: -16 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: 0.85 + index * 0.12, duration: 0.5, ease }}
                className="card flex items-center gap-4 rounded-xl p-4"
              >
                <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-white/5">
                  <Icon className="size-4 text-accent" aria-hidden />
                </span>
                <span>
                  <span className="block text-sm font-medium">{title}</span>
                  <span className="block text-sm text-muted">{text}</span>
                </span>
              </motion.li>
            ))}
          </ul>
        </div>

        <p className="text-xs text-muted">© {new Date().getFullYear()} Enterprise AI Platform</p>
      </section>

      <section className="relative flex items-center justify-center p-4 sm:p-8">
        <motion.div
          initial={{ opacity: 0, y: 24, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          transition={{ duration: 0.7, ease }}
          className="w-full max-w-md"
        >
          <div className="mb-6 flex items-center gap-3 lg:hidden">
            <Logo size={36} />
            <span className="font-semibold">Enterprise AI</span>
          </div>
          <div className="card relative overflow-hidden p-8">
            <div
              aria-hidden
              className="absolute inset-x-0 top-0 h-px"
              style={{ background: "linear-gradient(90deg, transparent, rgb(124 92 255 / 0.8), rgb(34 211 238 / 0.8), transparent)" }}
            />
            {children}
          </div>
        </motion.div>
      </section>
    </div>
  );
}
