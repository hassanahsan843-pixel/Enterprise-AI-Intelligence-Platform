import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, test, vi } from "vitest";

import { useCan } from "./permissions";
import { fetchMe } from "./session";

afterEach(() => vi.unstubAllGlobals());

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const me = {
  email: "a@acme.example",
  display_name: "A",
  permissions: ["documents.read", "chat.use"],
  roles: ["employee"],
  mfa_state: "ok",
};

test("controls follow the signed-in user's permissions", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(me), { status: 200 })));
  const { result } = renderHook(() => useCan(), { wrapper });
  expect(result.current.can("documents.read")).toBe(false); // nothing is offered before loading
  await waitFor(() => expect(result.current.can("documents.read")).toBe(true));
  expect(result.current.can("admin.users")).toBe(false);
  expect(result.current.roles).toEqual(["employee"]);
  expect(result.current.permissions).toEqual(["documents.read", "chat.use"]);
});

test("a signed-out user may use nothing", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ title: "Not signed in", status: 401 }), { status: 401 })),
  );
  const { result } = renderHook(() => useCan(), { wrapper });
  await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
  expect(result.current.can("chat.use")).toBe(false);
  expect(result.current.permissions).toEqual([]);
});

test("the session answer must have the expected shape", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ ...me, mfa_state: "maybe" }), { status: 200 })),
  );
  await expect(fetchMe()).rejects.toThrow();
});
