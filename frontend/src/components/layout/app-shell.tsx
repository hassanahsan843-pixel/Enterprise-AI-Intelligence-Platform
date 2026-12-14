"use client";

import { AnimatePresence, motion } from "motion/react";
import {
  FileText,
  LayoutDashboard,
  ListChecks,
  Menu,
  MessageSquareText,
  Search,
  Settings,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { Aurora, Logo } from "@/components/ui/background";
import { ScrollProgress, ease } from "@/components/ui/motion";
import { useCan } from "@/lib/permissions";

import { ApiStatus } from "./api-status";
import { ThemeSwitch } from "./theme-switch";
import { UserMenu } from "./user-menu";

const links = [
  { href: "/chat", label: "Chat", icon: MessageSquareText },
  { href: "/search", label: "Search", icon: Search },
  { href: "/documents", label: "Documents", icon: FileText },
  { href: "/workspace", label: "Tasks", icon: ListChecks },
  { href: "/settings", label: "Settings", icon: Settings },
  { href: "/admin", label: "Admin", icon: LayoutDashboard },
] as const;

function Nav({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { permissions } = useCan();
  const admin = permissions.some((p) => /^(users|roles|departments|settings|models|audit)\./.test(p));
  return (
    <nav aria-label="Main" className="flex flex-col gap-1">
      {links
        .filter((l) => admin || l.href !== "/admin")
        .map(({ href, label, icon: Icon }) => {
          const active = pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={`group relative flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition-colors ${
                active ? "text-foreground" : "text-muted hover:text-foreground"
              }`}
            >
              {active && (
                <motion.span
                  layoutId="nav-active"
                  className="absolute inset-0 rounded-xl"
                  style={{
                    background: "linear-gradient(90deg, rgb(124 92 255 / 0.28), rgb(34 211 238 / 0.08))",
                    boxShadow: "inset 0 0 0 1px rgb(124 92 255 / 0.35)",
                  }}
                  transition={{ type: "spring", stiffness: 380, damping: 32 }}
                />
              )}
              {active && (
                <motion.span
                  layoutId="nav-bar"
                  className="absolute top-2 bottom-2 left-0 w-0.5 rounded-full"
                  style={{ background: "var(--brand)" }}
                />
              )}
              <Icon
                className="relative size-4 transition-transform duration-300 group-hover:scale-110"
                aria-hidden
              />
              <span className="relative">{label}</span>
            </Link>
          );
        })}
    </nav>
  );
}

function Brand() {
  return (
    <Link href="/chat" className="flex items-center gap-3 px-2">
      <Logo size={34} />
      <span className="leading-tight">
        <span className="block text-sm font-semibold tracking-tight">Enterprise AI</span>
        <span className="block text-[11px] text-muted">Knowledge Intelligence</span>
      </span>
    </Link>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    document.body.style.overflow = open ? "hidden" : "";
    if (!open) return;
    const close = (event: KeyboardEvent) => event.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);

  return (
    <div className="relative flex min-h-screen">
      <Aurora />
      <ScrollProgress />

      {/* Desktop sidebar */}
      <aside className="glass sticky top-0 hidden h-screen w-64 shrink-0 flex-col justify-between border-y-0 border-l-0 p-4 md:flex">
        <div className="space-y-8">
          <Brand />
          <Nav />
        </div>
        <div className="space-y-3">
          <UserMenu />
          <ThemeSwitch />
          <ApiStatus />
        </div>
      </aside>

      {/* Mobile top bar and drawer */}
      <div className="glass fixed inset-x-0 top-0 z-40 flex items-center justify-between border-x-0 border-t-0 px-4 py-3 md:hidden"
        style={{ backgroundColor: "color-mix(in oklab, var(--background) 82%, transparent)" }}
      >
        <Brand />
        <button
          type="button"
          aria-label={open ? "Close menu" : "Open menu"}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="btn-ghost px-2.5"
        >
          {open ? <X className="size-5" /> : <Menu className="size-5" />}
        </button>
      </div>
      <AnimatePresence>
        {open && (
          <>
            <motion.div
              className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm md:hidden"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setOpen(false)}
            />
            <motion.aside
              className="glass fixed inset-y-0 left-0 z-50 flex w-72 flex-col justify-between bg-[var(--background-2)]/90 p-4 md:hidden"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ type: "spring", stiffness: 320, damping: 34 }}
            >
              <div className="space-y-8">
                <Brand />
                <Nav onNavigate={() => setOpen(false)} />
              </div>
              <div className="space-y-3">
                <UserMenu />
                <ThemeSwitch />
                <ApiStatus />
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>

      <main className="min-w-0 flex-1 px-4 pt-20 pb-10 md:px-10 md:pt-10">
        <motion.div
          key={pathname.split("/").slice(0, 2).join("/")}
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, ease }}
          className="mx-auto max-w-6xl"
        >
          {children}
        </motion.div>
      </main>
    </div>
  );
}
