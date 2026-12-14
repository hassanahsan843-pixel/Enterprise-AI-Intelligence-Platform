import type { NextConfig } from "next";

// The browser only ever talks to the Next.js origin; /backend/api/* is proxied to the API.
// Rewrites are resolved at build time, so the Docker build passes API_INTERNAL_URL as an ARG.
const apiUrl = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), geolocation=(), microphone=(self)" },
];

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  async rewrites() {
    // Only the API: metrics, health and API docs stay inside the network.
    return [
      { source: "/backend/api/:path*", destination: `${apiUrl}/api/:path*` },
      { source: "/backend/healthz", destination: `${apiUrl}/healthz` },
    ];
  },
  async redirects() {
    // A plain redirect with no page body (ZAP "big redirect").
    return [{ source: "/", destination: "/chat", permanent: false }];
  },
  async headers() {
    // Pages get a per-request policy with a nonce (src/proxy.ts). Files the proxy skips are
    // never documents, so they get a policy that allows nothing at all.
    const locked = [
      { key: "Content-Security-Policy", value: "default-src 'none'; frame-ancestors 'none'" },
    ];
    return [
      { source: "/:path*", headers: securityHeaders },
      { source: "/_next/static/:path*", headers: locked },
      { source: "/favicon.ico", headers: locked },
      { source: "/robots.txt", headers: locked },
    ];
  },
};

export default nextConfig;
