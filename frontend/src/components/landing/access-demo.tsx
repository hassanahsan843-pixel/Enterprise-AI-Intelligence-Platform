"use client";

import { motion } from "motion/react";
import { FileText, LockKeyhole } from "lucide-react";
import { useState } from "react";

import { ease } from "@/components/ui/motion";

const LEVELS = ["Public", "Internal", "Confidential", "Restricted"];
const PEOPLE = [
  { name: "Contractor", clearance: 0 },
  { name: "Employee", clearance: 1 },
  { name: "HR manager", clearance: 2 },
  { name: "Director", clearance: 3 },
];
const DOCUMENTS = [
  { title: "Press kit", level: 0 },
  { title: "Leave policy", level: 1 },
  { title: "Travel expenses", level: 1 },
  { title: "Salary bands", level: 2 },
  { title: "Supplier contract", level: 2 },
  { title: "Acquisition plan", level: 3 },
];

/** Pick a person and the documents above their clearance turn over. Sample data. */
export function AccessDemo() {
  const [person, setPerson] = useState(1);
  const { clearance } = PEOPLE[person];
  const open = DOCUMENTS.filter((d) => d.level <= clearance).length;
  return (
    <div>
      <div role="group" aria-label="View as" className="flex flex-wrap gap-2">
        {PEOPLE.map(({ name }, index) => (
          <button
            key={name}
            type="button"
            aria-pressed={person === index}
            onClick={() => setPerson(index)}
            className="rounded-lg border border-border px-3.5 py-2 text-sm text-muted transition hover:text-foreground aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:text-white"
          >
            {name}
          </button>
        ))}
      </div>
      <ul className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 sm:gap-4">
        {DOCUMENTS.map(({ title, level }, index) => {
          const allowed = level <= clearance;
          return (
            <li key={title} className="scene-3d h-40 sm:h-44">
              <motion.div
                className="solid-3d relative size-full"
                initial={false}
                animate={{ rotateY: allowed ? 0 : 180 }}
                transition={{ duration: 0.8, delay: index * 0.05, ease }}
              >
                <div aria-hidden={!allowed} className="face absolute inset-0 flex flex-col justify-between rounded-xl border border-border bg-panel p-4">
                  <FileText className="size-5 text-accent" aria-hidden />
                  <span>
                    <span className="block font-medium">{title}</span>
                    <span className="block text-sm text-muted">{LEVELS[level]}</span>
                  </span>
                </div>
                <div
                  aria-hidden={allowed}
                  className="face absolute inset-0 flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border-strong bg-background text-sm text-muted"
                  style={{ transform: "rotateY(180deg)" }}
                >
                  <LockKeyhole className="size-5" aria-hidden />
                  Not visible
                </div>
              </motion.div>
            </li>
          );
        })}
      </ul>
      <p role="status" className="mt-5 text-sm text-muted">
        {PEOPLE[person].name}: {open} of {DOCUMENTS.length} sample documents can be searched, cited or opened.
      </p>
    </div>
  );
}
