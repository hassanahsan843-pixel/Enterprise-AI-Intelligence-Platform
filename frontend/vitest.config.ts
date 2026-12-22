import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    // `pnpm test:coverage` (CI) fails below these. They cover the logic the app depends on
    // (API client, streaming, session and permissions, security headers, answer rendering, MFA
    // settings), not animation or page
    // markup,
    // which the browser tests exercise.
    coverage: {
      provider: "v8",
      include: ["src/lib/**", "src/proxy.ts", "src/components/chat/**", "src/components/settings/**", "src/components/landing/**"],
      exclude: ["**/*.test.*"],
      reporter: ["text-summary", "json-summary"],
      thresholds: { lines: 85, branches: 85, functions: 85, statements: 85 },
    },
  },
});
