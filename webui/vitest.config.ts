import path from "path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Mirrors tsconfig.json's "@/*" -> "./src/*" path alias, which components import via
// (e.g. `import { formatBytes } from "@/lib/api"`) — Vitest doesn't read tsconfig paths on its own.
const alias = { "@": path.resolve(__dirname, "./src") };
const setupFiles = ["./vitest.setup.ts"];

export default defineConfig({
  plugins: [react()],
  resolve: { alias },
  test: {
    // Every source file is measured, including ones no test imports (src/app, Sidebar); a file nobody tests counts as 0%.
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/__tests__/**", "src/**/__benchmarks__/**", "src/**/*.test.{ts,tsx}", "src/**/*.bench.{ts,tsx}"],
      thresholds: { lines: 100 },
    },
    // Pure-logic tests need no DOM ("node"); components and hooks (renderHook) need a real one
    // ("jsdom", slower, so only where required).
    projects: [
      {
        extends: true,
        test: {
          name: "node",
          environment: "node",
          setupFiles,
          include: ["src/**/*.test.{ts,tsx}"],
          exclude: ["src/components/**", "src/hooks/**", "src/app/**", "src/areas/**", "src/ui/**"],
        },
      },
      {
        extends: true,
        test: {
          name: "dom",
          environment: "jsdom",
          setupFiles,
          include: ["components", "hooks", "app", "areas", "ui"].map((part) => `src/${part}/**/*.test.{ts,tsx}`),
        },
      },
    ],
  },
});
