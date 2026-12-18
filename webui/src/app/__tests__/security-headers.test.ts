import { describe, expect, it } from "vitest";
// eslint-disable-next-line @typescript-eslint/no-require-imports
const config = require("../../../next.config.js");

describe("web UI security headers", () => {
  it("serves a CSP that blocks framing, plugins and foreign scripts, and sends no referrer", async () => {
    const [rule] = await config.headers();
    expect(rule.source).toBe("/:path*");
    const byKey = Object.fromEntries(rule.headers.map((h: { key: string; value: string }) => [h.key, h.value]));
    const csp: string = byKey["Content-Security-Policy"];
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).toContain("object-src 'none'");
    expect(csp).toContain("default-src 'self'");
    expect(csp).toMatch(/script-src 'self'/);
    expect(csp).not.toMatch(/script-src[^;]*https?:/);
    expect(byKey["Referrer-Policy"]).toBe("no-referrer");
    expect(byKey["X-Content-Type-Options"]).toBe("nosniff");
  });

  it("leaves the static export without a headers hook", () => {
    const saved = process.env.AV_STATIC_EXPORT;
    process.env.AV_STATIC_EXPORT = "1";
    try {
      delete require.cache[require.resolve("../../../next.config.js")];
      // eslint-disable-next-line @typescript-eslint/no-require-imports
      const exported = require("../../../next.config.js");
      expect(exported.headers).toBeUndefined();
      expect(exported.output).toBe("export");
    } finally {
      if (saved === undefined) delete process.env.AV_STATIC_EXPORT;
      else process.env.AV_STATIC_EXPORT = saved;
      delete require.cache[require.resolve("../../../next.config.js")];
    }
  });
});
