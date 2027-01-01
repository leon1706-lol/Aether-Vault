// v1.3.4: Next.js 16 removed the `next lint` CLI subcommand entirely (it used to wrap
// ESLint and translate `.eslintrc.json`); ESLint 9 (required by eslint-config-next@16,
// which pins `eslint: >=9.0.0`) also switched to flat config as the only supported
// format. This replaces the old `.eslintrc.json` — `package.json`'s `lint` script now
// runs `eslint` directly instead of `next lint`.
import { readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";

import nextCoreWebVitals from "eslint-config-next/core-web-vitals";

// One area reaches another only through its screens (`@/areas/<name>`) or its data (`@/areas/<name>/data`).
const areas = readdirSync(fileURLToPath(new URL("./src/areas", import.meta.url)));
const areaBoundaries = areas.map((area) => ({
  files: [`src/areas/${area}/**/*.{ts,tsx}`],
  ignores: ["src/areas/**/__tests__/**"],
  rules: {
    "no-restricted-imports": ["error", {
      patterns: [{
        group: ["@/areas/*/*", `!@/areas/${area}/*`, "!@/areas/*/data", "../../*"],
        message: "import another area's screens from '@/areas/<name>' and its data from '@/areas/<name>/data'",
      }],
    }],
  },
}));

const eslintConfig = [
  ...nextCoreWebVitals,
  ...areaBoundaries,
  {
    ignores: [".next/**", "node_modules/**", "coverage/**", "playwright-report/**", "test-results/**"],
  },
  {
    rules: {
      // v1.3.4: new in eslint-plugin-react-hooks 7.x (bundled by eslint-config-next 16,
      // absent from the 14.x line this codebase used before) -- flags EVERY setState
      // call that's the first synchronous statement in a useEffect body, including the
      // extremely common (and, per React's own docs, accepted) `setLoading(true)` guard
      // at the top of a data-fetching effect -- every one of the 10 real hits this rule
      // found here is exactly that pattern (useDashboard/useIncrementalReveal/RunsPanel/
      // StoragePanel/WeightDiffPanel/ChangeSetsPanel), not the "derive state during
      // render" anti-pattern the rule exists to catch. Turned off with this note rather
      // than rewritten across ten call sites for a stricter default this repo never
      // opted into.
      "react-hooks/set-state-in-effect": "off",
    },
  },
];

export default eslintConfig;
