"use client";

import { motion } from "motion/react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { SECTIONS } from "@/components/admin/sections";
import { AppShell } from "@/components/layout/app-shell";
import { useCan } from "@/lib/permissions";

export default function Layout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { can } = useCan();
  const links = [
    { href: "/admin", label: "Overview", permission: "audit.view" },
    ...Object.entries(SECTIONS).map(([key, section]) => ({
      href: `/admin/${key}`,
      label: section.title,
      permission: section.permission,
    })),
    { href: "/admin/settings", label: "Settings", permission: "settings.manage" },
  ].filter((link) => can(link.permission));

  return (
    <AppShell>
      <nav
        aria-label="Administration"
        className="card table-wrap mb-8 flex gap-1 rounded-2xl p-1.5 text-sm [scrollbar-width:none]"
      >
        {links.map((link) => {
          const active = pathname === link.href;
          return (
            <Link
              key={link.href}
              href={link.href}
              aria-current={active ? "page" : undefined}
              className={`relative shrink-0 rounded-xl px-3.5 py-2 whitespace-nowrap transition-colors ${
                active ? "text-foreground" : "text-muted hover:text-foreground"
              }`}
            >
              {active && (
                <motion.span
                  layoutId="admin-tab"
                  className="absolute inset-0 rounded-xl"
                  style={{ background: "linear-gradient(135deg, rgb(124 92 255 / 0.4), rgb(79 140 255 / 0.25))" }}
                  transition={{ type: "spring", stiffness: 400, damping: 34 }}
                />
              )}
              <span className="relative">{link.label}</span>
            </Link>
          );
        })}
      </nav>
      {children}
    </AppShell>
  );
}
