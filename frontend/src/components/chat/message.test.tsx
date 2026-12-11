import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";

import { Bubble, type Message } from "./message";

afterEach(cleanup);

const attack = '<img src=x onerror="window.pwned=1"> <script>window.pwned=1</script>';

function show(message: Partial<Message>) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Bubble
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
