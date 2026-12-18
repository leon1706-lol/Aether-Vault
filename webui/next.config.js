/** @type {import('next').NextConfig} */
// AV_STATIC_EXPORT=1 builds the static site the desktop app bundles; the default stays the standalone server.
const staticExport = process.env.AV_STATIC_EXPORT === "1";

// The page holds a sign-in session in memory, so it must not be framed, load foreign scripts or leak its URL.
// Inline scripts stay allowed because Next emits its bootstrap inline; the API may live on another origin.
const securityHeaders = [
  {
    key: "Content-Security-Policy",
    value: [
      "default-src 'self'",
      "script-src 'self' 'unsafe-inline'",
      "style-src 'self' 'unsafe-inline'",
      "img-src 'self' data: blob:",
      "font-src 'self' data:",
      "connect-src 'self' http: https:",
      "object-src 'none'",
      "base-uri 'self'",
      "form-action 'self'",
      "frame-ancestors 'none'",
    ].join("; "),
  },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "X-Content-Type-Options", value: "nosniff" },
];

const nextConfig = {
  output: staticExport ? "export" : "standalone",
  ...(staticExport ? {} : { headers: async () => [{ source: "/:path*", headers: securityHeaders }] }),
  ...(staticExport ? { images: { unoptimized: true } } : {}),
  env: {
    NEXT_PUBLIC_API_URL:
      process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
  },
};

module.exports = nextConfig;
module.exports.securityHeaders = securityHeaders;
