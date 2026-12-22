import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { nextQuality, rgb } from "@/components/ui/library-scene";

import { Landing } from "./landing";

beforeEach(() => {
  // jsdom has no layout: nothing ever scrolls into view and there is no WebGL.
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.stubGlobal("scrollTo", vi.fn());
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("colours are read in both forms the CSS build writes", () => {
  expect(rgb("#ffffff")).toEqual([1, 1, 1]);
  expect(rgb(" #fff")).toEqual([1, 1, 1]);
  expect(rgb("#0080ff")).toEqual([0, 128 / 255, 1]);
});

test("a slow machine gets less resolution, then no animation", () => {
  expect(nextQuality(1, 34)).toBe(1);
  expect(nextQuality(1, 35)).toBeCloseTo(0.7);
  expect(nextQuality(0.7, 35)).toBe(0.5);
  expect(nextQuality(0.5, 34)).toBe(0.5);
  expect(nextQuality(0.5, 35)).toBe(0);
});

test("the page reads complete without WebGL, and leads visitors to sign in", () => {
  render(<Landing signedIn={false} />);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Ask your company anything.");
  for (const link of screen.getAllByRole("link", { name: "Sign in" })) {
    expect(link.getAttribute("href")).toBe("/login");
  }
});

test("someone signed in is offered their workspace instead", () => {
  render(<Landing signedIn />);
  expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull();
  expect(screen.getAllByRole("link", { name: "Open workspace" })[0].getAttribute("href")).toBe("/chat");
});

test("documents above a person's clearance are hidden, at each level", () => {
  render(<Landing signedIn={false} />);
  for (const [person, open] of [["Contractor", 1], ["Employee", 3], ["HR manager", 5], ["Director", 6]] as const) {
    fireEvent.click(screen.getByRole("button", { name: person }));
    expect(screen.getByRole("status").textContent).toContain(`${person}: ${open} of 6`);
    const list = document.querySelector<HTMLElement>("#access ul")!;
    // The side facing away is hidden from screen readers too.
    expect(within(list).queryAllByText("Not visible").filter((e) => !e.closest("[aria-hidden=true]"))).toHaveLength(6 - open);
  }
});

test("choosing a task shows its sample result", async () => {
  render(<Landing signedIn={false} />);
  fireEvent.click(screen.getByRole("button", { name: /Cross-check/ }));
  expect(await screen.findByRole("cell", { name: "22 days" })).toBeTruthy();
});

test("the turn button scrolls to the other side", () => {
  render(<Landing signedIn={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Turn to the source" }));
  expect(window.scrollTo).toHaveBeenCalledWith(expect.objectContaining({ behavior: "smooth" }));
});
