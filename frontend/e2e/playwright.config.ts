import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: ".",
  // The journeys share one tenant and build on each other.
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 180_000, // uploads wait up to 120 s for the ingestion pipeline
  expect: { timeout: 20_000 },
  reporter: [["list"]],
  outputDir: "../test-results",
  use: { baseURL: "http://localhost:3000", trace: "retain-on-failure" },
});
