import { ApiError } from "@/lib/api";

type Data = Record<string, unknown>;

/** One server-sent event block, following the EventSource rules: "field: value" or
 * "field:value", repeated data lines joined by newlines, lines starting with ":" ignored.
 * Returns null for comments and for data that is not a JSON object. */
export function parseEvent(block: string): { name: string; data: Data; id?: string } | null {
  let name = "";
  let id: string | undefined;
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    const at = line.indexOf(":");
    const field = at === -1 ? line : line.slice(0, at);
    const value = at === -1 ? "" : line.slice(at + 1).replace(/^ /, "");
    if (field === "event") name = value;
    else if (field === "data") data.push(value);
    else if (field === "id") id = value;
  }
  if (!name) return null;
  try {
    const parsed: unknown = JSON.parse(data.join("\n") || "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    return { name, data: parsed as Data, id };
  } catch {
    return null;
  }
}

/** Send a question and report the server's events. Reconnects once if the connection drops;
 * the answer keeps generating on the server and is not asked for again. */
export async function streamAnswer(
  conversationId: string,
  content: string,
  signal: AbortSignal,
  onEvent: (name: string, data: Data) => void,
): Promise<void> {
  const csrf = document.cookie.split("; ").find((c) => c.startsWith("eap_csrf="));
  let messageId = "";
  let lastId = "";
  let finished = false;

  async function read(response: Response) {
    if (!response.ok || !response.body) {
      const body = (await response.json().catch(() => null)) as { detail?: string } | null;
      throw new ApiError(body?.detail ?? response.statusText, response.status);
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value.replace(/\r\n?/g, "\n");
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const event = parseEvent(block);
        if (!event) continue; // keep-alive comment or an event we cannot read
        const { name, data } = event;
        lastId = event.id ?? lastId;
        if (name === "answer_start") messageId = String(data.message_id);
        if (name === "answer_complete" || name === "error") finished = true;
        onEvent(name, data);
      }
    }
  }

  try {
    await read(
      await fetch("/backend/api/v1/chat/stream", {
        method: "POST",
        credentials: "include",
        signal,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf?.slice("eap_csrf=".length) ?? "",
        },
        body: JSON.stringify({
          conversation_id: conversationId,
          content,
          client_message_id: crypto.randomUUID(),
        }),
      }),
    );
  } catch (failure) {
    if (signal.aborted || failure instanceof ApiError || !messageId) throw failure;
  }
  if (!finished && messageId) {
    const query = lastId ? `?last_event_id=${lastId}` : "";
    await read(
      await fetch(`/backend/api/v1/chat/messages/${messageId}/events${query}`, {
        credentials: "include",
        signal,
      }),
    );
  }
}
