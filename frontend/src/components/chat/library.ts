import { z } from "zod";

import { apiFetch } from "@/lib/api";

/** Conversations, workspaces, saved prompts, bookmarks, sharing and exports. */

export const conversationSchema = z.object({
  id: z.string(),
  title: z.string(),
  pinned: z.boolean().default(false),
  archived: z.boolean().default(false),
});
export type Conversation = z.infer<typeof conversationSchema>;
export const conversationsSchema = z.object({ items: z.array(conversationSchema) });

export const workspaceSchema = z.object({
  id: z.string(),
  name: z.string(),
  document_filter: z.record(z.string(), z.unknown()),
});
export const savedPromptSchema = z.object({
  id: z.string(),
  title: z.string(),
  body: z.string(),
  visibility: z.string(),
});
export const bookmarkSchema = z.object({
  message_id: z.string(),
  conversation_id: z.string(),
  excerpt: z.string(),
});
const page = <T extends z.ZodTypeAny>(item: T) => z.object({ items: z.array(item) });
export const workspacesSchema = page(workspaceSchema);
export const savedPromptsSchema = page(savedPromptSchema);
export const bookmarksSchema = page(bookmarkSchema);

export type View = "recent" | "archived" | "shared";

export function conversationsPath(view: View, workspace: string | null): string {
  const query = new URLSearchParams({ limit: "100" });
  if (view !== "shared") query.set("archived", String(view === "archived"));
  if (view === "shared") query.set("shared", "true");
  if (workspace && view !== "shared") query.set("workspace_id", workspace);
  return `/api/v1/chat/conversations?${query}`;
}

/** Pinned first; otherwise the server's order (newest first). */
export function ordered(items: Conversation[]): Conversation[] {
  return [...items.filter((c) => c.pinned), ...items.filter((c) => !c.pinned)];
}

const json = { "Content-Type": "application/json" };

export async function send(path: string, method: string, body?: unknown): Promise<unknown> {
  return apiFetch(path, z.unknown(), {
    method,
    headers: json,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export const EXPORT_FORMATS = [
  ["pdf", "PDF"],
  ["docx", "Word"],
  ["xlsx", "Excel"],
  ["md", "Markdown"],
  ["csv", "CSV"],
] as const;

const exportSchema = z.object({ id: z.string(), status: z.string(), download_url: z.string().nullable() });

/** Render the conversation on the server and return where to download it. */
export async function exportConversation(id: string, format: string): Promise<string> {
  const made = await apiFetch("/api/v1/exports", exportSchema, {
    method: "POST",
    headers: json,
    body: JSON.stringify({ source_type: "conversation", source_id: id, format }),
  });
  if (!made.download_url) throw new Error("The export is not ready");
  return `/backend${made.download_url}`;
}

/** "a@b.example" becomes the API's email principal; ids pass through. */
export function sharePrincipal(value: string): string | null {
  const text = value.trim();
  if (/^(user|group|dept):[0-9a-f-]{36}$/.test(text)) return text;
  if (/^[^@\s]+@[^@\s]+$/.test(text)) return `email:${text}`;
  return null;
}
