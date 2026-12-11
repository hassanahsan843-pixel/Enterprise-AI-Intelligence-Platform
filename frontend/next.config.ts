import type { NextConfig } from "next";

// The browser only ever talks to the Next.js origin; /backend/api/* is proxied to the API.
// Rewrites are resolved at build time, so the Docker build passes API_INTERNAL_URL as an ARG.
const apiUrl = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

const securityHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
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
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders }];
  },
};

export default nextConfig;
