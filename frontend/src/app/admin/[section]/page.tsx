"use client";

import { useParams } from "next/navigation";

import { Resource } from "@/components/admin/resource";
import { SECTIONS } from "@/components/admin/sections";
import { Settings } from "@/components/admin/settings";

export default function Page() {
  const { section } = useParams<{ section: string }>();
  if (section === "settings") return <Settings />;
  const found = SECTIONS[section];
  if (!found) return <p className="text-sm text-muted">No such page.</p>;
  return <Resource key={section} section={found} />;
}
