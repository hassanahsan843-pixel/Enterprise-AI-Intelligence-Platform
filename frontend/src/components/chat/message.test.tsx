import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { Bubble, type Message } from "./message";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const attack = '<img src=x onerror="window.pwned=1"> <script>window.pwned=1</script>';

function show(message: Partial<Message>, props: Partial<Parameters<typeof Bubble>[0]> = {}) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Bubble
        {...props}
        message={{
          id: "1",
          role: "assistant",
          content: "",
          status: "complete",
          confidence: null,
          citations: [],
          ...message,
        }}
      />
    </QueryClientProvider>,
  );
}

test("model output and document text are shown as text, never as markup", () => {
  const { container } = show({
    content: `${attack} [click](javascript:alert(1))`,
    citations: [
      {
        marker: "S1",
        document_id: "d",
        title: attack,
        page: 1,
        section: [attack],
        quote: attack,
      },
    ],
  });
  expect(container.querySelector("img, script, a")).toBeNull();
  expect(container.textContent).toContain("<script>");
});

test("a partly verified answer says so and can be rated", () => {
  show({ content: "Leave is 25 days [S1].", confidence: "partial" });
  expect(screen.getByText(/could not be verified/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Helpful" })).toBeTruthy();
});

test("a question has no rating buttons", () => {
  show({ role: "user", content: "How much leave?" });
  expect(screen.queryByRole("button")).toBeNull();
});

const cited = {
  marker: "S1",
  document_id: "doc-1",
  title: "Leave policy",
  page: 2,
  section: [],
  quote: "25 days",
};

function respond(status: number, body: unknown) {
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(
    async () => new Response(JSON.stringify(body), { status }),
  );
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

test("copy, bookmark and regenerate act on this answer", () => {
  const writeText = vi.fn(async () => undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const onBookmark = vi.fn();
  const onRegenerate = vi.fn();
  show({ id: "m7", content: "Leave is 25 days." }, { onBookmark, onRegenerate, bookmarked: false });
  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(writeText).toHaveBeenCalledWith("Leave is 25 days.");
  expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy();
  const bookmark = screen.getByRole("button", { name: "Bookmark" });
  expect(bookmark.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(bookmark);
  expect(onBookmark).toHaveBeenCalledWith("m7", true);
  fireEvent.click(screen.getByRole("button", { name: "Regenerate" }));
  expect(onRegenerate).toHaveBeenCalledWith("m7");
});

test("a bookmarked answer can be unbookmarked", () => {
  const onBookmark = vi.fn();
  show({ id: "m8" }, { onBookmark, bookmarked: true });
  const button = screen.getByRole("button", { name: "Bookmarked" });
  expect(button.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(button);
  expect(onBookmark).toHaveBeenCalledWith("m8", false);
});

test("rating sends the answer's id with the CSRF token and marks the choice", async () => {
  document.cookie = "eap_csrf=tok";
  const fetch = respond(201, {});
  show({ id: "m9", content: "x" });
  fireEvent.click(screen.getByRole("button", { name: "Not helpful" }));
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Not helpful" }).getAttribute("aria-pressed")).toBe(
      "true",
    ),
  );
  const [url, init = {}] = fetch.mock.calls[0];
  expect(url).toBe("/backend/api/v1/feedback");
  expect(JSON.parse(String(init.body))).toEqual({ message_id: "m9", rating: "down" });
  expect(new Headers(init.headers).get("X-CSRF-Token")).toBe("tok");
});

test("a cited page opens on request and says so when access has been removed", async () => {
  const fetch = respond(200, { text: "Employees receive 25 days.", page: 2, page_count: 3 });
  show({ content: "Leave is 25 days [S1].", citations: [cited] });
  expect(fetch).not.toHaveBeenCalled(); // nothing is fetched until asked
  fireEvent.click(screen.getByText(/Leave policy/));
  fireEvent.click(screen.getByRole("button", { name: "View page" }));
  expect(await screen.findByText("Employees receive 25 days.")).toBeTruthy();
  expect(String(fetch.mock.calls[0]?.[0])).toBe("/backend/api/v1/documents/doc-1/preview?page=2");
  cleanup();

  respond(403, { title: "Forbidden", status: 403 });
  show({ content: "Leave is 25 days [S1].", citations: [cited] });
  fireEvent.click(screen.getByText(/Leave policy/));
  fireEvent.click(screen.getByRole("button", { name: "View page" }));
  expect(await screen.findByText("You can no longer open this.")).toBeTruthy();
});
