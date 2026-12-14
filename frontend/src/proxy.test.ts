import { describe, expect, it } from "vitest";

import { contentSecurityPolicy } from "./proxy";

const directives = (policy: string) =>
  Object.fromEntries(
    policy.split("; ").map((d) => {
      const [name, ...values] = d.split(" ");
      return [name, values];
    }),
  );

describe("content security policy", () => {
  it("only runs scripts carrying this request's nonce", () => {
    const p = directives(contentSecurityPolicy("abc", false, true));
    expect(p["script-src"]).toEqual(["'self'", "'nonce-abc'", "'strict-dynamic'"]);
    expect(p["script-src"]).not.toContain("'unsafe-inline'");
    expect(p["script-src"]).not.toContain("'unsafe-eval'");
  });

  it("blocks framing, plugins, foreign connections and base tag tricks", () => {
    const p = directives(contentSecurityPolicy("n", false, true));
    expect(p["frame-ancestors"]).toEqual(["'none'"]);
    expect(p["object-src"]).toEqual(["'none'"]);
    expect(p["connect-src"]).toEqual(["'self'"]);
    expect(p["base-uri"]).toEqual(["'self'"]);
    expect(p["form-action"]).toEqual(["'self'"]);
    expect(p["default-src"]).toEqual(["'self'"]);
  });

  it("upgrades insecure requests only when served over https", () => {
    expect(contentSecurityPolicy("n", false, true)).toContain("upgrade-insecure-requests");
    expect(contentSecurityPolicy("n", false, false)).not.toContain("upgrade-insecure-requests");
  });

  it("relaxes eval and websockets only for the development server", () => {
    const dev = directives(contentSecurityPolicy("n", true, false));
    expect(dev["script-src"]).toContain("'unsafe-eval'");
    expect(dev["connect-src"]).toContain("ws:");
  });
});
