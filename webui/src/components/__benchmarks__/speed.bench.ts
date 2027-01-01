import { Bench } from "tinybench";
import { expect, test } from "vitest";

import { buildGraph } from "@/areas/vault/CommitGraph";
import { extractMetricKeys } from "@/areas/runs/MetricsChart";
import { type Commit } from "@/areas/vault/data";

const SYNTHETIC_COMMIT_COUNT = 200;

function makeSyntheticCommits(count: number): Commit[] {
  const commits: Commit[] = [];
  for (let i = 0; i < count; i++) {
    commits.push({
      hash: `hash_${i}`,
      message: `commit ${i}`,
      author: "bench",
      timestamp: new Date(Date.now() - i * 1000).toISOString(),
      parent_hash: i > 0 ? `hash_${i - 1}` : null,
      root_tree_hash: null,
      tags: [],
      metrics: { accuracy: i / count, loss: 1 - i / count },
    });
  }
  return commits;
}

const commits = makeSyntheticCommits(SYNTHETIC_COMMIT_COUNT);

test("speed", async () => {
  const bench = new Bench({ time: 500 });
  bench.add(`buildGraph() (${SYNTHETIC_COMMIT_COUNT} commits)`, () => {
    buildGraph(commits);
  });
  bench.add(`extractMetricKeys() (${SYNTHETIC_COMMIT_COUNT} commits)`, () => {
    extractMetricKeys(commits);
  });
  await bench.run();
  console.table(bench.table());
  expect(bench.tasks.every((task) => task.result?.state === "completed")).toBe(true);
}, 30_000);
