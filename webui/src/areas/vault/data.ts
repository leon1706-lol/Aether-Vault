// The repository as the registry tells it: commits, branches, projects and storage.
import { fetchJSON, fetchHealth, type HealthResponse } from "@/lib/api";

export * from "./branchGraph";
export * from "./checkpoints";

export interface TreeLayer {
  name: string;
  hash: string;
  size: number;
}

export interface Commit {
  hash: string;
  message: string;
  author: string;
  timestamp: string | null;
  parent_hash: string | null;
  // Merge commits list every parent here (the server reconstructs parent_hash +
  // extra_parents into one array); optional so fixtures/older payloads without it still
  // render through the parent_hash fallback.
  parents?: string[];
  root_tree_hash: string | null;
  tags: string[];
  metrics: Record<string, number | string>;
  tree?: Record<string, { hash: string; size: number; type: string; layers: TreeLayer[] }>;
  project_id?: string;
  project_name?: string;
}

export interface Ref {
  [branchName: string]: string; // branch -> commit hash
}

export interface Project {
  project_id: string;
  project_name: string;
  commit_count: number;
  last_push: string | null;
}

export interface StorageStats {
  total_objects: number;
  total_size_bytes: number;
  object_count?: number;
}

export interface GCResult {
  status: string;
  alive_objects: number;
  deleted_objects: number;
  reused_trees: number;
}

export interface DashboardData {
  health: HealthResponse | null;
  refs: Ref;
  commits: Commit[];
  stats: StorageStats | null;
  error: string | null;
}

// `limit` (V1.6.3): the dashboard polls this endpoint, and the server pages it since
// V1.6.3 (default 1000, max 5000) -- 200 is plenty for the branches panel and keeps the
// steady-state poll small. Callers that need every ref page with `offset`.
export async function fetchRefs(projectId?: string | null, limit = 200): Promise<Ref> {
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  params.set("limit", String(limit));
  return fetchJSON<Ref>(`/api/refs?${params.toString()}`);
}

export async function fetchProjects(): Promise<Project[]> {
  const data = await fetchJSON<{ projects: Project[] }>("/api/projects");
  return data.projects ?? [];
}

// ref_name may itself contain a "/" (project_id/branch namespacing) — the server's
// {ref_name:path} route expects that slash literal in the URL path, not percent-encoded,
// so this intentionally does not encodeURIComponent the whole name (matches how
// python/av_engine/client.py builds the same URL).
export async function createRef(refName: string, commitHash: string): Promise<void> {
  await fetchJSON(`/api/refs/${refName}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ commit_hash: commitHash }),
  });
}

export async function fetchCommit(hash: string): Promise<Commit> {
  return fetchJSON<Commit>(`/api/commits/${hash}`);
}

export async function fetchStats(): Promise<StorageStats> {
  return fetchJSON<StorageStats>("/api/stats");
}

export interface CommitListResponse {
  commits: Commit[];
  total: number;
  limit: number;
  offset: number;
  next_offset: number | null;
}

// Fetch the most recent commits in a single request. The server already returns them
// newest-first with parent_hash for graph edges, so there's no need to walk the parent
// chain one commit at a time.
export async function fetchCommits(limit = 40, projectId?: string | null): Promise<Commit[]> {
  const qs = projectId ? `&project_id=${encodeURIComponent(projectId)}` : "";
  const data = await fetchJSON<CommitListResponse>(`/api/commits?limit=${limit}${qs}`);
  return data.commits ?? [];
}

// Same endpoint as fetchCommits, but with ?include_layers=true — returns full per-commit
// trees in one request. Capped lower than fetchCommits' default since each commit's
// response is much heavier with its full tree attached.
export async function fetchCommitsWithLayers(limit = 30, projectId?: string | null): Promise<Commit[]> {
  const qs = projectId ? `&project_id=${encodeURIComponent(projectId)}` : "";
  const data = await fetchJSON<CommitListResponse>(
    `/api/commits?limit=${limit}&include_layers=true${qs}`
  );
  return data.commits ?? [];
}

// Same endpoint as fetchCommits, but offset-aware and returning the pagination envelope
// (next_offset/total) so a panel can implement its own "Load more" without changing the
// shared fixed-window fetchCommits used by the dashboard hook.
export async function fetchCommitsPage(
  limit = 40,
  offset = 0,
  projectId?: string | null
): Promise<CommitListResponse> {
  const qs = projectId ? `&project_id=${encodeURIComponent(projectId)}` : "";
  return fetchJSON<CommitListResponse>(`/api/commits?limit=${limit}&offset=${offset}${qs}`);
}

// projectId is optional — when unset, the dashboard shows commits/refs from every
// project on this shared registry. Stats stay unscoped: they describe the shared object
// store, which is deliberately deduplicated across projects.
export async function fetchDashboardData(projectId?: string | null): Promise<DashboardData> {
  // Each sub-fetch catches its own rejection (a safe empty fallback so one flaky
  // endpoint doesn't blank the whole dashboard) but must still record the failure, or a
  // genuinely empty registry and an unreachable one would look identical to every panel.
  const failures: string[] = [];
  const describe = (label: string) => (err: unknown) => {
    failures.push(`${label}: ${err instanceof Error ? err.message : String(err)}`);
  };

  const [health, refs, stats, commits] = await Promise.all([
    fetchHealth().catch((err) => {
      describe("health")(err);
      return null;
    }),
    fetchRefs(projectId).catch((err) => {
      describe("refs")(err);
      return {};
    }),
    fetchStats().catch((err) => {
      describe("stats")(err);
      return null;
    }),
    fetchCommits(40, projectId).catch((err) => {
      describe("commits")(err);
      return [];
    }),
  ]);

  return {
    health, refs, commits, stats,
    error: failures.length ? failures.join("; ") : null,
  };
}
