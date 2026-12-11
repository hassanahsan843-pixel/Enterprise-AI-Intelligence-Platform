import { ApiError } from "@/lib/api";

type Data = Record<string, unknown>;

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
      buffer += value;
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const fields = new Map(
          block.split("\n").map((line) => {
            const at = line.indexOf(": ");
            return [line.slice(0, at), line.slice(at + 2)] as const;
          }),
        );
        const name = fields.get("event");
        if (!name) continue; // keep-alive comment
        const data = JSON.parse(fields.get("data") ?? "{}") as Data;
        lastId = fields.get("id") ?? lastId;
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
