/* Automatic accessibility checks (axe-core, WCAG 2.2 A and AA rules) on every main page, in
 * the dark and the light theme. Automatic checks find roughly a third of real problems; they
 * do not replace testing with a screen reader and a keyboard. Runs before journeys.spec.ts
 * (files run in name order), so administrators have not enrolled a second factor yet. */
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const slug = process.env.E2E_TENANT ?? "";
const password = process.env.E2E_PASSWORD ?? "";
const TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

test.describe.configure({ mode: "serial" });

async function check(page: Page, path: string) {
  await page.goto(path);
  await page.waitForLoadState("networkidle");
  // Wait for entrance animations to settle, so contrast is measured on final colours.
  await page.waitForTimeout(800);
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  const problems = result.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`,
  );
  expect(problems, `${path}\n${problems.join("\n")}`).toEqual([]);
}

async function signIn(page: Page, mailbox: string) {
  await page.goto("/login");
  await page.getByLabel("Company").fill(slug);
  await page.getByLabel("Email").fill(`${mailbox}@${slug}.example`);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/chat/);
}

for (const theme of ["dark", "light"] as const) {
  test(`pages pass automatic accessibility checks (${theme} theme)`, async ({ page, context }) => {
    await context.addCookies([{ name: "eap_theme", value: theme, url: "http://localhost:3000" }]);
    await check(page, "/");
    await check(page, "/login");
    await signIn(page, "employee");
    for (const path of ["/chat", "/search", "/documents", "/workspace", "/settings"]) {
      await check(page, path);
    }
  });
}
