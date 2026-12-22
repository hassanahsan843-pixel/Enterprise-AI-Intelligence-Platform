import { createHmac } from "node:crypto";

import { expect, test, type Page } from "@playwright/test";

const slug = process.env.E2E_TENANT ?? "";
const password = process.env.E2E_PASSWORD ?? "";
const LEAVE = "Employees receive 25 days of paid annual leave per year.";

test.describe.configure({ mode: "serial" });

async function signIn(page: Page, mailbox: string) {
  await page.goto("/login");
  await page.getByLabel("Company").fill(slug);
  await page.getByLabel("Email").fill(`${mailbox}@${slug}.example`);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

/** The current RFC 6238 code for a base32 secret. */
function totp(secret: string): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const bits = [...secret.replace(/=+$/, "")]
    .map((c) => alphabet.indexOf(c).toString(2).padStart(5, "0"))
    .join("");
  const key = Buffer.from(bits.match(/.{8}/g)!.map((byte) => parseInt(byte, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const digest = createHmac("sha1", key).update(counter).digest();
  const offset = digest[digest.length - 1] & 0xf;
  const value = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return value.toString().padStart(6, "0");
}

async function upload(page: Page, title: string, body: string) {
  await page.goto("/documents");
  await page.getByLabel("File").setInputFiles({
    name: `${title}.txt`,
    mimeType: "text/plain",
    buffer: Buffer.from(body),
  });
  await page.getByLabel("Title").fill(title);
  await page.getByLabel("Everyone in the company can read it").check();
  await page.getByRole("button", { name: "Upload" }).click();
  const row = page.getByRole("row", { name: new RegExp(title) });
  // Virus scan, parsing and embedding on CPU: under load this has taken over 50 s.
  await expect(row).toContainText("published", { timeout: 120_000 });
}

async function ask(page: Page, question: string) {
  await page.goto("/chat");
  await page.getByLabel("Your question").fill(question);
  await page.getByRole("button", { name: "Send" }).click();
}

test("a visitor turns an answer over to its source and goes on to sign in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Ask your company");
  await page.getByRole("button", { name: "Turn to the source" }).click();
  await expect(page.getByRole("button", { name: "Back to the answer" })).toBeVisible();
  await page.getByRole("button", { name: "Director" }).click();
  await expect(page.getByText("Director: 6 of 6 sample documents")).toBeVisible();
  await page.getByRole("banner").getByRole("link", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("a knowledge manager publishes a document", async ({ page }) => {
  await signIn(page, "knowledge");
  await expect(page).toHaveURL(/\/chat/);
  await upload(page, "Leave policy", LEAVE);
});

test("an employee gets a cited answer and can open the cited page", async ({ page }) => {
  await signIn(page, "employee");
  await expect(page).toHaveURL(/\/chat/);
  await ask(page, "How many days of annual leave do employees receive?");
  // the answer's citation marker is drawn as a superscript "S1"
  const answer = page.locator("p", { hasText: "25 days of paid annual leave per year" });
  await expect(answer.locator("sup", { hasText: "S1" })).toBeVisible();
  await page.getByText(/\[S1\] Leave policy/).click();
  await page.getByRole("button", { name: "View page" }).click();
  await expect(page.getByRole("button", { name: "Hide page" })).toBeVisible();
  await expect(page.locator("details p.whitespace-pre-wrap")).toContainText(LEAVE);
  await page.getByRole("button", { name: "Helpful", exact: true }).click();
  await expect(page.getByRole("button", { name: "Helpful", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
});

test("an employee runs a summary task and gets a report", async ({ page }) => {
  await signIn(page, "employee");
  await expect(page).toHaveURL(/\/chat/);
  await page.goto("/workspace");
  await page.getByLabel("Task").selectOption("summarize");
  await page.locator('select[name="documents"]').selectOption({ label: "Leave policy" });
  await page.getByRole("button", { name: "Start" }).click();
  const run = page.locator("details").first();
  await expect(run.locator("summary")).toContainText("succeeded", { timeout: 60_000 });
  await run.locator("summary").click();
  await expect(run.getByRole("cell", { name: LEAVE })).toBeVisible();
  const download = page.waitForEvent("download");
  await run.getByRole("link", { name: "Download DOCX" }).click();
  expect((await download).suggestedFilename()).toBe("report.docx");
});

test("a question the documents cannot answer is declined", async ({ page }) => {
  await signIn(page, "employee");
  await expect(page).toHaveURL(/\/chat/);
  await ask(page, "What is the recipe for sourdough bread?");
  await expect(page.getByText(/couldn't find anything|don't answer/)).toBeVisible();
});

test("an answer can be stopped", async ({ page }) => {
  await signIn(page, "employee");
  await expect(page).toHaveURL(/\/chat/);
  await ask(page, "slowly: how many days of annual leave do employees receive?");
  await expect(page.getByText("Writing the answer…")).toBeVisible();
  await page.getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("button", { name: "Send" })).toBeVisible();
});

test("controls an employee may not use are not offered", async ({ page }) => {
  await signIn(page, "employee");
  await expect(page).toHaveURL(/\/chat/);
  await page.goto("/documents");
  await expect(page.getByRole("heading", { name: "Documents" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Upload" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Admin" })).toHaveCount(0);
  // Typing the address does not help: the API refuses.
  await page.goto("/admin/users");
  await expect(page.getByText("Not permitted")).toBeVisible();
});

test("markup in a document is never executed", async ({ page }) => {
  const attack = 'The lunch code is <img src=x onerror="window.pwned=1"> blue-seven.';
  await signIn(page, "knowledge");
  await expect(page).toHaveURL(/\/chat/);
  await upload(page, "Lunch note", attack);
  await ask(page, "What is the lunch code?");
  await expect(page.getByRole("button", { name: "Helpful", exact: true })).toBeVisible();
  await page.goto("/search");
  await page.getByLabel("Search documents").fill("lunch code");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByRole("heading", { name: "Lunch note" })).toBeVisible();
  expect(await page.evaluate(() => (window as { pwned?: number }).pwned)).toBeUndefined();
});

test("an administrator enrols a second factor and manages the organization", async ({ page }) => {
  await signIn(page, "admin");
  await page.getByRole("button", { name: "Set up authenticator" }).click();
  const secret = await page.locator("code").innerText();
  await page.getByLabel(/Code from your authenticator/).fill(totp(secret));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page).toHaveURL(/\/chat/);

  await page.goto("/admin/departments");
  await page.getByRole("button", { name: "Add" }).click();
  await page.getByLabel("Name").fill("Research");
  await page.getByLabel("Code").fill("RND");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: "Research" })).toBeVisible();

  const research = page.getByRole("row", { name: /Research/ });
  await research.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Name").fill("Research and development");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: "Research and development" })).toBeVisible();

  await page.goto("/admin/roles");
  await page.getByRole("button", { name: "Add" }).click();
  await page.getByLabel("Name").fill("Reader");
  await page.getByLabel("Permissions").selectOption(["documents.read"]);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: "Reader" })).toBeVisible();

  await page.goto("/admin/users");
  await page.getByRole("button", { name: "Add" }).click();
  await page.getByLabel("Email").fill(`new@${slug}.example`);
  await page.getByLabel("Name").fill("New Person");
  await page.getByLabel("Roles").selectOption({ label: "Reader" });
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("cell", { name: "New Person" })).toBeVisible();

  await page.goto("/admin/models");
  await page.getByRole("button", { name: "Add" }).click();
  await page.getByLabel("Provider").selectOption({ label: "ollama" });
  await page.getByLabel("Model name").fill("another-model");
  await page.getByRole("button", { name: "Save" }).click();
  const model = page.getByRole("row", { name: /another-model/ });
  await model.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Default").check();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved.")).toBeVisible();

  page.on("dialog", (dialog) => void dialog.accept());
  await model.getByRole("button", { name: "Delete" }).click();
  await expect(model).toContainText("deprecated");

  await page.goto("/admin/settings");
  await expect(page.getByText("Only the platform administrator can change quotas.")).toBeVisible();
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText("Saved.")).toBeVisible();

  await page.goto("/admin");
  await expect(page.getByText("Active users")).toBeVisible();
});
