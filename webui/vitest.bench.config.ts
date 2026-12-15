import path from "path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// `npm run bench`: vitest 5 has no built-in bench runner, so the benchmark files drive tinybench from inside a test.
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  test: { environment: "node", include: ["src/**/*.bench.ts"] },
});
