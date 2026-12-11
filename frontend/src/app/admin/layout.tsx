"use client";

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
      <nav aria-label="Administration" className="mb-6 flex flex-wrap gap-1 text-sm">
        {links.map((link) => (
          <Link
            key={link.href}
            href={link.href}
            aria-current={pathname === link.href ? "page" : undefined}
            className="rounded-md px-3 py-1 hover:bg-border aria-[current=page]:bg-border"
          >
            {link.label}
          </Link>
        ))}
      </nav>
      {children}
    </AppShell>
  );
}
