import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  // The journeys share one tenant and build on each other.
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 20_000 },
  reporter: [["list"]],
  outputDir: "../test-results",
  use: { baseURL: "http://localhost:3000", trace: "retain-on-failure" },
});
