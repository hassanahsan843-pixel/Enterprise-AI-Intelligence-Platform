"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { useCan } from "@/lib/permissions";

import { ApiStatus } from "./api-status";
import { UserMenu } from "./user-menu";

const links = [
  { href: "/chat", label: "Chat" },
  { href: "/search", label: "Search" },
  { href: "/documents", label: "Documents" },
  { href: "/workspace", label: "Tasks" },
  { href: "/settings", label: "Settings" },
  { href: "/admin", label: "Admin" },
] as const;

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { permissions } = useCan();
  const admin = permissions.some((p) => /^(users|roles|departments|settings|models|audit)\./.test(p));
  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex shrink-0 flex-col justify-between border-b border-border p-4 md:w-56 md:border-r md:border-b-0">
        <nav aria-label="Main" className="flex flex-wrap gap-1 md:flex-col">
          <p className="w-full font-semibold md:mb-3">Enterprise AI</p>
          {links.filter((l) => admin || l.href !== "/admin").map(({ href, label }) => {
            const active = pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={`rounded-md px-3 py-2 text-sm ${active ? "bg-border font-medium" : "hover:bg-border"}`}
              >
                {label}
              </Link>
            );
          })}
        </nav>
        <div>
          <UserMenu />
          <ApiStatus />
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-4 md:p-8">{children}</main>
    </div>
  );
}
