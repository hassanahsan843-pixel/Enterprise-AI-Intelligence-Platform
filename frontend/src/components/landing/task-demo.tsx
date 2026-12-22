"use client";

import { AnimatePresence, motion } from "motion/react";
import { BarChart3, FileDiff, ListTree, ScanSearch } from "lucide-react";
import { useState } from "react";

import { ease } from "@/components/ui/motion";

const TASKS = [
  {
    icon: FileDiff,
    name: "Compare",
    text: "Two versions of a contract or policy, difference by difference.",
    head: ["Clause", "Before", "After"],
    rows: [
      ["Notice period", "30 days", "60 days"],
      ["Payment terms", "Net 30", "Net 45"],
      ["Liability cap", "Not stated", "12 months of fees"],
    ],
  },
  {
    icon: ListTree,
    name: "Summarize",
    text: "The points that matter, each quoted from its page.",
    head: ["Document", "Point", "Source"],
    rows: [
      ["Leave policy", "25 days of paid leave per year", "Page 4"],
      ["Travel expenses", "Receipts are due within 30 days", "Page 2"],
      ["Security policy", "Report incidents the same day", "Page 7"],
    ],
  },
  {
    icon: ScanSearch,
    name: "Cross-check",
    text: "Figures that disagree between documents, side by side.",
    head: ["Figure", "Handbook", "Contract"],
    rows: [
      ["Annual leave", "25 days", "22 days"],
      ["Probation", "3 months", "6 months"],
    ],
  },
  {
    icon: BarChart3,
    name: "Business figures",
    text: "Sales, expenses and headcount by month or department.",
    head: ["Department", "Expenses", "Headcount"],
    rows: [
      ["Sales", "48,200", "14"],
      ["Engineering", "61,750", "22"],
      ["Finance", "19,300", "6"],
    ],
  },
];

/** The four document tasks, each with a small sample of its result. */
export function TaskDemo() {
  const [active, setActive] = useState(0);
  const task = TASKS[active];
  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)] lg:gap-14">
      <div role="group" aria-label="Task" className="divide-y divide-border border-y border-border">
        {TASKS.map(({ icon: Icon, name, text }, index) => (
          <button
            key={name}
            type="button"
            aria-pressed={active === index}
            onClick={() => setActive(index)}
            className="group relative flex w-full items-start gap-4 py-5 pl-4 text-left"
          >
            {active === index && (
              <motion.span layoutId="task-mark" className="absolute top-5 bottom-5 left-0 w-1 bg-primary" transition={{ duration: 0.4, ease }} />
            )}
            <Icon className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
            <span>
              <span className="block text-lg font-medium tracking-tight">{name}</span>
              <span className="mt-0.5 block text-sm text-muted">{text}</span>
            </span>
          </button>
        ))}
      </div>
      <div className="scene-3d">
        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={task.name}
            initial={{ rotateY: -80, opacity: 0 }}
            animate={{ rotateY: 0, opacity: 1 }}
            exit={{ rotateY: 80, opacity: 0 }}
            transition={{ duration: 0.32, ease: "easeOut" }}
            className="card overflow-hidden"
          >
            <p className="flex justify-between border-b border-border px-5 py-4 text-sm font-medium">
              {task.name} <span className="font-normal text-muted">Sample result</span>
            </p>
            <div className="table-wrap" tabIndex={0} role="region" aria-label={`${task.name}, sample result`}>
              <table className="w-full text-left text-sm">
                <thead className="text-muted">
                  <tr>
                    {task.head.map((cell) => (
                      <th key={cell} scope="col" className="px-5 py-3 font-medium">{cell}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border border-t border-border">
                  {task.rows.map((row) => (
                    <tr key={row[0]}>
                      {row.map((cell, index) => (
                        <td key={index} className={`px-5 py-4 ${index ? "tabular-nums" : "font-medium"}`}>{cell}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  );
}
