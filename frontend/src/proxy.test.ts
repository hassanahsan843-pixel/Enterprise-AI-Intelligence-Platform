// @vitest-environment node
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { config, contentSecurityPolicy, proxy } from "./proxy";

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

describe("proxy", () => {
  const page = (url = "http://localhost:3000/chat", headers: Record<string, string> = {}) =>
    proxy(new NextRequest(url, { headers }));
  const nonceOf = (policy: string | null) => /'nonce-([^']+)'/.exec(policy ?? "")?.[1];

  it("gives every request a fresh nonce and hands the same one to the page", () => {
    const first = page();
    const second = page();
    const nonce = nonceOf(first.headers.get("Content-Security-Policy"));
    expect(nonce).toBeTruthy();
    expect(nonce).not.toBe(nonceOf(second.headers.get("Content-Security-Policy")));
    // Next.js reads the request headers set here to put the nonce on its own scripts.
    expect(first.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
    expect(nonceOf(first.headers.get("x-middleware-request-content-security-policy"))).toBe(nonce);
  });

  it("isolates the page from other origins", () => {
    const response = page();
    expect(response.headers.get("Cross-Origin-Opener-Policy")).toBe("same-origin");
    expect(response.headers.get("Cross-Origin-Embedder-Policy")).toBe("require-corp");
    expect(response.headers.get("Cross-Origin-Resource-Policy")).toBe("same-origin");
  });

  it("treats a request as https when it arrived over https or through an https proxy", () => {
    const csp = (r: ReturnType<typeof page>) => r.headers.get("Content-Security-Policy") ?? "";
    expect(csp(page("http://localhost:3000/"))).not.toContain("upgrade-insecure-requests");
    expect(csp(page("https://eap.example/"))).toContain("upgrade-insecure-requests");
    const proxied = page("http://localhost:3000/", { "x-forwarded-proto": "https" });
    expect(csp(proxied)).toContain("upgrade-insecure-requests");
  });

  it("runs on pages but not on proxied API calls or static files", () => {
    const pattern = new RegExp(`^${config.matcher[0].source}$`);
    for (const path of ["/chat", "/", "/admin/users", "/login"]) expect(pattern.test(path)).toBe(true);
    for (const path of ["/backend/api/v1/users/me", "/_next/static/x.js", "/favicon.ico"])
      expect(pattern.test(path)).toBe(false);
  });
});
