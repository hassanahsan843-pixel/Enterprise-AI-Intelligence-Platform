"use client";

import { useScroll } from "motion/react";
import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useCallback, useRef } from "react";

import { ThemeSwitch } from "@/components/layout/theme-switch";
import { Logo } from "@/components/ui/background";
import { LibraryScene, type Placement } from "@/components/ui/library-scene";
import { Reveal, ScrollProgress } from "@/components/ui/motion";

import { AccessDemo } from "./access-demo";
import { FlipAnswer } from "./flip-answer";
import { TaskDemo } from "./task-demo";

const STEPS = [
  {
    title: "Your documents, read and in order.",
    text: "PDFs, Office files, emails and scans are checked for viruses, read, and indexed by wording and by meaning.",
  },
  {
    title: "Pages you may not open turn away.",
    text: "Access is decided before anything is searched. What a person can’t read never reaches their results or their answer.",
  },
  {
    title: "The few passages that answer.",
    text: "The assistant writes from those passages alone, and marks the one behind each sentence.",
  },
];

const SAFEGUARDS = [
  ["Runs on your own hardware", "The language model is local by default. Nothing is sent to an outside AI service unless you allow it."],
  ["Organizations kept apart", "The database itself refuses to return another organization’s rows."],
  ["Files checked on arrival", "Every upload is scanned for viruses, then read by an isolated service."],
  ["Sign-in you control", "Single sign-on, and a required second factor for administrators."],
  ["A record of what happened", "Sign-ins, access decisions and changes are kept in an audit log."],
  ["A person has the last word", "Reports meant for outside the company wait for approval."],
];

const clamp = (n: number) => Math.min(Math.max(n, 0), 1);

/** Beside the words on wide screens. On narrow ones: below the headline, then above each step. */
function place(phase: number, aspect: number): Placement {
  if (aspect > 1.15) return { x: 0.46, y: -0.03, zoom: 0.92 };
  return { x: 0, y: -0.52 + 0.88 * clamp(phase * 1.6), zoom: 0.4 + 0.12 * clamp(aspect) };
}

export function Landing({ signedIn }: { signedIn: boolean }) {
  const story = useRef<HTMLDivElement>(null);
  const { scrollYProgress } = useScroll({ target: story, offset: ["start start", "end end"] });
  const phase = useCallback(() => clamp(scrollYProgress.get()) * 3, [scrollYProgress]);
  const enter = signedIn ? { href: "/chat", label: "Open workspace" } : { href: "/login", label: "Sign in" };

  return (
    <>
      <a href="#main" className="btn-primary fixed top-3 left-3 z-[60] -translate-y-20 focus:translate-y-0">
        Skip to content
      </a>
      <ScrollProgress />
      <header className="glass fixed inset-x-0 top-0 z-50 border-x-0 border-t-0">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-5 md:px-8">
          <Link href="/" className="group/brand flex items-center gap-3 font-semibold tracking-tight">
            <Logo size={30} />
            <span className="max-[380px]:sr-only">Enterprise AI</span>
          </Link>
          <nav aria-label="Sections" className="hidden gap-7 text-sm text-muted md:flex">
            {[["#sources", "Sources"], ["#access", "Access"], ["#tasks", "Tasks"], ["#safeguards", "Safeguards"]].map(([href, label]) => (
              <a key={href} href={href} className="transition hover:text-foreground">{label}</a>
            ))}
          </nav>
          <div className="flex items-center gap-3">
            <div className="hidden w-28 sm:block"><ThemeSwitch /></div>
            <Link href={enter.href} className="btn-primary py-2">{enter.label}</Link>
          </div>
        </div>
      </header>

      <main id="main" className="overflow-x-clip">
        <div ref={story} className="relative">
          <div className="absolute inset-0">
            <div className="sticky top-0 h-[100svh]">
              <LibraryScene phase={phase} place={place} />
              {/* Keeps the words readable where pages drift behind them. */}
              <div className="absolute inset-y-0 left-0 hidden w-1/2 bg-gradient-to-r from-background from-60% to-transparent lg:block" />
            </div>
          </div>
          <div className="relative mx-auto max-w-6xl px-5 md:px-8">
            <section className="flex min-h-[100svh] items-start pt-28 lg:items-center lg:pt-16">
              <div className="max-w-xl">
                <h1 className="display">
                  Ask your company <span className="marker marker-draw">anything.</span>
                </h1>
                <p className="mt-6 max-w-md text-base leading-relaxed text-muted md:text-lg">
                  Answers from your own policies, contracts and reports, each one tied to the page
                  it came from.
                </p>
                <div className="mt-8 flex flex-wrap gap-3">
                  <Link href={enter.href} className="btn-primary px-5 py-3">
                    {enter.label} <ArrowRight className="size-4" aria-hidden />
                  </Link>
                  <a href="#sources" className="btn-ghost bg-panel px-5 py-3">See how it works</a>
                </div>
              </div>
            </section>
            {STEPS.map(({ title, text }) => (
              <section key={title} className="flex min-h-[100svh] items-end pb-10 lg:items-center lg:pb-0">
                <div className="max-w-md max-lg:rounded-xl max-lg:border max-lg:border-border max-lg:bg-panel max-lg:p-6">
                  <h2 className="headline">{title}</h2>
                  <p className="mt-4 text-base leading-relaxed text-muted md:text-lg">{text}</p>
                </div>
              </section>
            ))}
          </div>
        </div>

        <FlipAnswer />

        <section id="access" className="scroll-mt-16 border-y border-border bg-background-2 py-24 md:py-32">
          <div className="mx-auto grid max-w-6xl gap-12 px-5 md:px-8 lg:grid-cols-[1fr_1.35fr] lg:gap-16">
            <Reveal>
              <h2 className="headline">One library. Each person sees their own.</h2>
              <p className="mt-5 max-w-md text-base leading-relaxed text-muted md:text-lg">
                Every document has a classification and a list of who may read it. Choose a person
                and watch what turns away.
              </p>
            </Reveal>
            <AccessDemo />
          </div>
        </section>

        <section id="tasks" className="mx-auto max-w-6xl scroll-mt-16 px-5 py-24 md:px-8 md:py-32">
          <Reveal className="mb-12 max-w-2xl">
            <h2 className="headline">Hand over the reading, too.</h2>
            <p className="mt-5 text-base leading-relaxed text-muted md:text-lg">
              Run a task across several documents and export the result to Word, Excel or Markdown.
            </p>
          </Reveal>
          <TaskDemo />
        </section>

        <section id="safeguards" className="mx-auto max-w-6xl scroll-mt-16 px-5 pb-24 md:px-8 md:pb-32">
          <Reveal>
            <h2 className="headline max-w-2xl">Built for documents you can’t afford to leak.</h2>
          </Reveal>
          <dl className="mt-12 grid gap-x-12 md:grid-cols-2">
            {SAFEGUARDS.map(([term, detail]) => (
              <div key={term} className="border-t border-border py-6">
                <dt className="text-lg font-medium tracking-tight">{term}</dt>
                <dd className="mt-1.5 max-w-md leading-relaxed text-muted">{detail}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section className="bg-primary text-white">
          <div className="mx-auto flex max-w-6xl flex-col items-start gap-8 px-5 py-20 md:flex-row md:items-center md:justify-between md:px-8 md:py-24">
            <h2 className="headline max-w-xl">The answer is already in your documents.</h2>
            <Link href={enter.href} className="btn shrink-0 bg-mark px-6 py-3.5 text-base text-mark-ink hover:brightness-95">
              {enter.label} <ArrowRight className="size-4" aria-hidden />
            </Link>
          </div>
        </section>
      </main>
      <footer className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-5 py-8 text-sm text-muted md:px-8">
        <span>© {new Date().getFullYear()} Enterprise AI Platform</span>
        <div className="w-28 sm:hidden"><ThemeSwitch /></div>
      </footer>
    </>
  );
}
