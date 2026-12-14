import { describe, expect, it } from "vitest";

import { conversationsPath, ordered, sharePrincipal } from "./library";

describe("chat library helpers", () => {
  it("asks for the right conversations", () => {
    expect(conversationsPath("recent", null)).toBe("/api/v1/chat/conversations?limit=100&archived=false");
    expect(conversationsPath("archived", "w1")).toContain("archived=true&workspace_id=w1");
    // Shared conversations belong to other people's workspaces.
    expect(conversationsPath("shared", "w1")).toBe("/api/v1/chat/conversations?limit=100&shared=true");
  });

  it("puts pinned conversations first and keeps the order otherwise", () => {
    const items = ["a", "b", "c"].map((id) => ({ id, title: id, pinned: id === "c", archived: false }));
    expect(ordered(items).map((c) => c.id)).toEqual(["c", "a", "b"]);
  });

  it("turns an email address into a share principal", () => {
    expect(sharePrincipal(" ana@acme.example ")).toBe("email:ana@acme.example");
    expect(sharePrincipal("user:0190a1b2-0000-7000-8000-000000000001")).toBe(
      "user:0190a1b2-0000-7000-8000-000000000001",
    );
    expect(sharePrincipal("ana")).toBeNull();
  });
});
