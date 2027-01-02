// Canary results and the anomalies the registry reports.
import { fetchJSON } from "@/lib/api";

export interface CanaryResult {
  id: number;
  project_id: string;
  improver_id: string;
  suite_object_id: string;
  passed: boolean;
  details: unknown;
  run_id: string | null;
  created_at: string | null;
}

export interface AnomalyEvent {
  id: number;
  ts: string | null;
  kind: string;
  project_id: string | null;
  payload: Record<string, unknown> & { type?: string };
}

export async function fetchCanaryResults(
  opts: { projectId?: string | null; improverId?: string; limit?: number } = {}
): Promise<CanaryResult[]> {
  const params = new URLSearchParams({ limit: String(opts.limit ?? 50) });
  if (opts.projectId) params.set("project_id", opts.projectId);
  if (opts.improverId) params.set("improver_id", opts.improverId);
  const data = await fetchJSON<{ canary_results: CanaryResult[] }>(`/api/canary-results?${params.toString()}`);
  return data.canary_results ?? [];
}

export async function fetchAnomalyEvents(
  opts: { projectId?: string | null; since?: number; limit?: number } = {}
): Promise<AnomalyEvent[]> {
  const params = new URLSearchParams({
    kinds: "anomaly", since: String(opts.since ?? 0), limit: String(opts.limit ?? 50),
  });
  if (opts.projectId) params.set("project_id", opts.projectId);
  const data = await fetchJSON<{ events: AnomalyEvent[] }>(`/api/events?${params.toString()}`);
  return data.events ?? [];
}
