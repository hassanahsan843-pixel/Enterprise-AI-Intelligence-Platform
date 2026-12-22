"use client";

import { motion, useMotionValueEvent, useReducedMotion, useScroll, useSpring, useTransform } from "motion/react";
import { FileText, RotateCw } from "lucide-react";
import { useRef, useState } from "react";

import { Logo } from "@/components/ui/background";

const FACE = "face absolute inset-0 overflow-hidden rounded-2xl";
/** How thick the page is, as stacked layers one pixel and a half apart. */
const EDGE = [-6, -4.5, -3, -1.5, 0, 1.5, 3, 4.5, 6];

/** One object with two sides: the answer on the front, the page it came from on the back.
 * Scrolling turns it; the button scrolls to the other side, so there is one source of truth. */
export function FlipAnswer() {
  const section = useRef<HTMLElement>(null);
  const reduced = useReducedMotion();
  const [flipped, setFlipped] = useState(false);
  const { scrollYProgress } = useScroll({ target: section, offset: ["start start", "end end"] });
  const angle = useTransform(scrollYProgress, (p) =>
    reduced ? (p > 0.5 ? 180 : 0) : 180 * Math.min(Math.max((p - 0.22) / 0.5, 0), 1),
  );
  const smooth = useSpring(angle, { stiffness: 120, damping: 24, mass: 0.6 });
  // The page lifts towards the reader halfway through the turn.
  const lift = useTransform(smooth, (a) => 1 + 0.07 * Math.sin((Math.PI * a) / 180));
  const lean = useTransform(smooth, (a) => 8 - 5 * Math.sin((Math.PI * a) / 180));
  useMotionValueEvent(angle, "change", (a) => setFlipped(a > 90));

  function turn() {
    const element = section.current;
    if (!element) return;
    const top = element.getBoundingClientRect().top + window.scrollY;
    const room = element.offsetHeight - window.innerHeight;
    window.scrollTo({ top: top + room * (flipped ? 0.05 : 0.85), behavior: reduced ? "auto" : "smooth" });
  }

  return (
    <section ref={section} id="sources" className="relative h-[260vh]">
      <div className="sticky top-0 flex min-h-screen items-center overflow-hidden py-20">
        <div className="mx-auto grid w-full max-w-6xl items-center gap-10 px-5 md:px-8 lg:grid-cols-[1fr_1.05fr] lg:gap-16">
          <div>
            <h2 className="headline">Every answer has a page behind it.</h2>
            <p className="mt-5 max-w-md text-base leading-relaxed text-muted md:text-lg">
              Each sentence carries a marker. Turn the answer over and you are on the page it came
              from, at the passage it rests on. When your documents don’t say, the assistant tells
              you so instead of guessing.
            </p>
            <button type="button" onClick={turn} className="btn-ghost mt-7">
              <RotateCw className="size-4" aria-hidden />
              {flipped ? "Back to the answer" : "Turn to the source"}
            </button>
          </div>

          <div className="scene-3d mx-auto w-full max-w-[30rem]">
            <motion.div
              className="solid-3d relative aspect-[1/1.04] max-h-[68vh] w-full"
              style={{ rotateY: smooth, rotateX: lean, scale: lift }}
            >
              {EDGE.map((z) => (
                <span
                  key={z}
                  aria-hidden
                  className="absolute inset-0 rounded-2xl"
                  style={{ transform: `translateZ(${z}px)`, background: "var(--paper-back)" }}
                />
              ))}

              <div
                className={`${FACE} flex flex-col border border-border bg-panel p-5 sm:p-7`}
                style={{ transform: "translateZ(7px)" }}
              >
                <p className="flex items-center gap-2.5 text-sm font-medium">
                  <Logo size={26} /> Answer
                </p>
                <p className="mt-6 ml-auto max-w-[85%] rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-sm text-white">
                  How many days of annual leave do I get?
                </p>
                <p className="mt-6 text-lg leading-snug font-medium tracking-tight sm:text-2xl">
                  You receive 25 days of paid annual leave per year.{" "}
                  <span className="marker font-mono text-[0.65em]">S1</span>
                </p>
                <p className="mt-3 text-base leading-relaxed text-muted">
                  Agree the dates with your manager before you take them.{" "}
                  <span className="marker font-mono text-[0.75em]">S1</span>
                </p>
                <p className="mt-auto flex items-center gap-2 border-t border-border pt-4 text-sm text-muted">
                  <FileText className="size-4 shrink-0 text-accent" aria-hidden />
                  [S1] Leave policy, page 4
                </p>
              </div>

              <div
                className={`${FACE} bg-white p-6 text-[#27324a] sm:p-9`}
                style={{ transform: "rotateY(180deg) translateZ(7px)" }}
              >
                <p className="flex justify-between text-xs text-[#5a667f]">
                  <span>Leave policy</span>
                  <span>Page 4</span>
                </p>
                <p className="mt-5 text-xl font-semibold tracking-tight sm:text-2xl">3. Annual leave</p>
                <div className="mt-4 space-y-3.5 text-sm leading-relaxed sm:text-base">
                  <p>This section applies to all employees on a permanent or fixed-term contract.</p>
                  <p>
                    <motion.span
                      className="marker"
                      initial={false}
                      animate={{ backgroundSize: flipped ? "100% 100%" : "0% 100%" }}
                      transition={{ duration: 0.8, delay: flipped ? 0.25 : 0, ease: [0.65, 0, 0.2, 1] }}
                    >
                      Employees receive 25 days of paid annual leave per year.
                    </motion.span>{" "}
                    Leave is agreed with your manager before it is taken.
                  </p>
                  <p>Public holidays are not counted as annual leave.</p>
                </div>
                <p className="absolute inset-x-6 bottom-6 border-t border-[#d9e0ec] pt-3 text-xs text-[#5a667f] sm:inset-x-9">
                  Sample document
                </p>
              </div>
            </motion.div>
          </div>
        </div>
      </div>
    </section>
  );
}
