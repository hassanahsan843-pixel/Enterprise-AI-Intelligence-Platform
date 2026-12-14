import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Markdown, parseBlocks } from "./markdown";

describe("parseBlocks", () => {
  it("reads headings, lists, tables and code", () => {
    const blocks = parseBlocks(
      [
        "## Leave",
        "Employees get **25 days** [S1].",
        "",
        "- one",
        "- two",
        "  continued",
        "1. first",
        "2) second",
        "| Grade | Days |",
        "|---|:--:|",
        "| A | 25 |",
        "```",
        "raw <b>text</b>",
        "```",
      ].join("\n"),
    );
    expect(blocks.map((b) => b.kind)).toEqual(["heading", "paragraph", "list", "list", "table", "code"]);
    expect(blocks[2]).toEqual({ kind: "list", ordered: false, items: ["one", "two continued"] });
    expect(blocks[3]).toMatchObject({ ordered: true, items: ["first", "second"] });
    expect(blocks[4]).toEqual({ kind: "table", header: ["Grade", "Days"], rows: [["A", "25"]] });
  });

  it("keeps an unclosed code fence to the end", () => {
    expect(parseBlocks("```\nlet x")).toEqual([{ kind: "code", text: "let x" }]);
  });
});

describe("Markdown", () => {
  it("renders inline styles and citation markers", () => {
    const { container } = render(<Markdown text={"Use `form A`, *quickly* and **always** [S2]."} />);
    expect(container.querySelector("code")?.textContent).toBe("form A");
    expect(container.querySelector("em")?.textContent).toBe("quickly");
    expect(container.querySelector("strong")?.textContent).toBe("always");
    expect(container.querySelector("sup")?.textContent).toBe("S2");
  });

  it("never turns text into markup", () => {
    const { container } = render(
      <Markdown text={'<img src=x onerror="alert(1)"> and <script>alert(2)</script>'} />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(screen.getByText(/onerror/)).toBeTruthy();
  });

  it("renders a table with header cells", () => {
    render(<Markdown text={"| a | b |\n| - | - |\n| 1 | 2 |"} />);
    expect(screen.getAllByRole("columnheader").map((c) => c.textContent)).toEqual(["a", "b"]);
    expect(screen.getAllByRole("cell").map((c) => c.textContent)).toEqual(["1", "2"]);
  });
});
