import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { applyTheme, currentTheme, ThemeSwitch } from "./theme-switch";

afterEach(() => applyTheme("system"));

describe("ThemeSwitch", () => {
  it("applies and remembers the chosen theme", () => {
    render(<ThemeSwitch />);
    fireEvent.click(screen.getByRole("radio", { name: "Light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.cookie).toContain("eap_theme=light");
    expect(screen.getByRole("radio", { name: "Light theme" }).getAttribute("aria-checked")).toBe("true");
    fireEvent.click(screen.getByRole("radio", { name: "System theme" }));
    expect(currentTheme()).toBe("system");
    expect(document.cookie).not.toContain("eap_theme=light");
  });
});
