import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

const lint = async (code: string) =>
  (await new ESLint().lintText(code, { filePath: "src/areas/runs/planted.ts" }))[0].messages
    .filter((m) => m.ruleId === "no-restricted-imports").length;

describe("areas keep to each other's front doors", () => {
  it("refuses the inside of another area", async () => {
    expect(await lint('import { CommitList } from "@/areas/vault/CommitList";\nexport default CommitList;\n')).toBe(1);
    expect(await lint('import { x } from "../../lib/api";\nexport default x;\n')).toBe(1);
  }, 30_000);

  it("allows another area's screens and data, and the area's own files", async () => {
    const code = 'import { CommitGraph } from "@/areas/vault";\nimport { fetchCommits } from "@/areas/vault/data";\n'
      + 'import { lineageChain } from "@/areas/runs/runDetail";\nexport default [CommitGraph, fetchCommits, lineageChain];\n';
    expect(await lint(code)).toBe(0);
  }, 30_000);
});
