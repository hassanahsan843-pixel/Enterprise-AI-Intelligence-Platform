import { z } from "zod";

const problemSchema = z.object({
  title: z.string(),
  status: z.number(),
  detail: z.string().optional(),
  request_id: z.string().optional(),
});

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function readCookie(name: string): string {
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? match.slice(name.length + 1) : "";
}

/** Fetch JSON from the backend and validate it against a schema. */
export async function apiFetch<T>(
  path: string,
  schema: z.ZodType<T>,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method ?? "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD") {
    headers.set("X-CSRF-Token", readCookie("eap_csrf"));
  }
  const response = await fetch(`/backend${path}`, { credentials: "include", ...init, headers });
  const body: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    const problem = problemSchema.safeParse(body);
    throw new ApiError(
      problem.success ? (problem.data.detail ?? problem.data.title) : response.statusText,
      response.status,
      response.headers.get("X-Request-ID") ?? undefined,
    );
  }
  return schema.parse(body);
}
