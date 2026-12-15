/** @type {import('next').NextConfig} */
// AV_STATIC_EXPORT=1 builds the static site the desktop app bundles; the default stays the standalone server.
const staticExport = process.env.AV_STATIC_EXPORT === "1";

const nextConfig = {
  output: staticExport ? "export" : "standalone",
  ...(staticExport ? { images: { unoptimized: true } } : {}),
  env: {
    NEXT_PUBLIC_API_URL:
      process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
  },
};

module.exports = nextConfig;
