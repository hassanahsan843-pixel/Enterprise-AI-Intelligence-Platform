"use client";

import { motion } from "motion/react";
import Link from "next/link";
import type { ReactNode } from "react";

import { Logo } from "@/components/ui/background";
import { LibraryScene, type Placement } from "@/components/ui/library-scene";
import { ease } from "@/components/ui/motion";

const place = (): Placement => ({ x: 0.12, y: 0.3, zoom: 0.92 });

function Brand() {
  return (
    <Link href="/" className="group/brand inline-flex items-center gap-3 font-semibold tracking-tight">
      <Logo size={34} />
      Enterprise AI
    </Link>
  );
}

/** The frame around the sign-in and password pages: the library on the left, the form on the
 * right. The form turns into place like a page. */
export function AuthFrame({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[1.15fr_1fr]">
      <section className="relative hidden flex-col justify-between overflow-hidden border-r border-border p-10 lg:flex xl:p-14">
        <div className="absolute inset-0">
          <LibraryScene place={place} />
          {/* Keeps the words readable where pages drift behind them. */}
          <div className="absolute inset-x-0 top-0 h-40 bg-gradient-to-b from-background from-45% to-transparent" />
          <div className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-background from-45% to-transparent" />
        </div>
        <div className="relative">
          <Brand />
        </div>
        <div className="relative max-w-lg">
          <h2 className="headline">
            Ask your company <span className="marker marker-draw">anything.</span>
          </h2>
          <p className="mt-4 max-w-md leading-relaxed text-muted">
            Answers from the documents you may read, each one tied to the page it came from.
          </p>
        </div>
      </section>

      <main className="flex items-center justify-center bg-background-2 px-5 py-10 sm:p-10">
        <motion.div
          initial={{ opacity: 0, rotateY: -35, x: 30 }}
          animate={{ opacity: 1, rotateY: 0, x: 0 }}
          transition={{ duration: 0.8, ease }}
          style={{ transformPerspective: 1400, transformOrigin: "left center" }}
          className="w-full max-w-sm"
        >
          <div className="mb-10 lg:hidden">
            <Brand />
          </div>
          {children}
        </motion.div>
      </main>
    </div>
  );
}
