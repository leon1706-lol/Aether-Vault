// Runs and their metric series.
import { fetchJSON } from "@/lib/api";

export * from "./runDetail";

export interface Run {
  id: string;
  project_id: string;
  name: string | null;
  status: "created" | "running" | "completed" | "failed";
  parent_run_id: string | null;
  created_by: string | null;
  metrics_summary: Record<string, number | string>;
  created_at: string | null;
  completed_at: string | null;
  commit_hashes?: string[];
  // v1.2.2 env snapshot/replay: content id of the run's environment snapshot object
  // (fetchable via GET /api/objects/{id}; `av replay <run-id>` renders it).
  env_snapshot_id?: string | null;
  // v1.2.5: opt-in pointer to a published .avh context-memory object (`av handoff
  // --publish`) — null unless the repo owner explicitly published one.
  avh_object_id?: string | null;
  // The most recent `av promote`/merge policy decision made for this run's active
  // commit; null until the first decision for this run.
  policy_outcome?: { decision: "allow" | "deny"; rule: string | null; at: string } | null;
}

// Server-computed semantic summary shape returned by GET /api/runs/{id}/summary — a
// smaller sibling of runDetail.ts's client-side TreeDiffSummary (no chunk-dedup/
// layer-movement fields). null when the run has fewer than two linked commits with tree data.
export interface RunServerSemanticSummary {
  files: { added: string[]; removed: string[]; changed: string[] };
  totals: { bytes_before: number; bytes_after: number };
  summary: string;
}

export interface RunLineageEntry {
  id: string;
  name: string | null;
  status: Run["status"];
}

export interface RunSummary {
  run: Run;
  lineage: RunLineageEntry[];
  commits: Array<{
    hash: string;
    message: string;
    metrics: Record<string, number | string>;
    timestamp: string | null;
  }>;
  total_commits: number;
  semantic_summary: RunServerSemanticSummary | null;
  env_snapshot_id: string | null;
  avh_object_id: string | null;
}

// One request for the run-detail view (lineage + linked commits + a server-computed
// semantic summary); runDetail.ts's pure client-side functions stay as the
// fallback/test surface.
export async function fetchRunSummary(runId: string): Promise<RunSummary> {
  return fetchJSON<RunSummary>(`/api/runs/${encodeURIComponent(runId)}/summary`);
}

export interface RunMetricPoint {
  hash: string;
  message: string;
  metrics: Record<string, number | string>;
  timestamp: string | null;
  linked_at: string | null;
}

// The full per-commit metric series for a run, oldest-linked-first, paging through the
// uncapped GET /api/runs/{id}/metrics endpoint. `maxPoints` bounds memory use so a
// runaway run with tens of thousands of linked commits can't hang the tab.
export async function fetchRunMetrics(
  runId: string,
  { pageLimit = 200, maxPoints = 5000 }: { pageLimit?: number; maxPoints?: number } = {}
): Promise<RunMetricPoint[]> {
  const points: RunMetricPoint[] = [];
  let cursor: string | null = null;
  do {
    const params = new URLSearchParams({ limit: String(pageLimit) });
    if (cursor) params.set("cursor", cursor);
    const page: { points: RunMetricPoint[]; next_cursor: string | null } = await fetchJSON(
      `/api/runs/${encodeURIComponent(runId)}/metrics?${params.toString()}`
    );
    points.push(...page.points);
    cursor = page.next_cursor;
  } while (cursor && points.length < maxPoints);
  return points;
}

export async function fetchRuns(
  opts: { projectId?: string | null; status?: string; limit?: number } = {}
): Promise<Run[]> {
  const params = new URLSearchParams();
  if (opts.projectId) params.set("project_id", opts.projectId);
  if (opts.status) params.set("status", opts.status);
  params.set("limit", String(opts.limit ?? 50));
  const data = await fetchJSON<{ runs: Run[] }>(`/api/runs?${params.toString()}`);
  return data.runs ?? [];
}

// Single run incl. linked commit hashes; the panel composes lineage/metrics/semantic
// summary client-side from this + fetchCommit.
export async function fetchRun(runId: string): Promise<Run> {
  return fetchJSON<Run>(`/api/runs/${encodeURIComponent(runId)}`);
}

// Lightweight poll target for the live badge: newest event id (0 when none yet).
export async function fetchLatestEventId(): Promise<number> {
  const data = await fetchJSON<{ events: { id: number }[] }>("/api/events?limit=1");
  return data.events?.[0]?.id ?? 0;
}
