"use client";

import { motion } from "motion/react";

import { ease } from "./motion";

const LINES = [70, 100, 92, 100, 60];
const FACE = "face absolute inset-0 rounded-lg border border-border-strong shadow-lg";

/** A small page that turns over once to show the highlighted passage, and again on hover. */
export function PageFlip() {
  return (
    <div aria-hidden className="scene-3d mb-8 h-28 w-20" style={{ perspective: 600 }}>
      <motion.div
        className="solid-3d relative size-full"
        initial={{ rotateY: 180, rotateZ: -8, y: 16 }}
        animate={{ rotateY: 0, rotateZ: -4, y: 0 }}
        whileHover={{ rotateY: 360, rotateZ: 0 }}
        transition={{ duration: 1.1, ease }}
      >
        <div className={`${FACE} space-y-2.5 bg-white p-3 pt-4`}>
          {LINES.map((width, index) => (
            <span
              key={index}
              className={`block ${index === 2 ? "h-2.5 bg-mark" : "h-1.5 bg-[#c3cddf]"}`}
              style={{ width: `${width}%` }}
            />
          ))}
        </div>
        <div
          className={`${FACE} bg-[var(--paper-back)]`}
          style={{ transform: "rotateY(180deg)" }}
        />
      </motion.div>
    </div>
  );
}
