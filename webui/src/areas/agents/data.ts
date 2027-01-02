// Improver versions and their change sets.
import { fetchJSON } from "@/lib/api";

export interface ImproverVersion {
  id: string;
  project_id: string;
  manifest_object_id: string;
  parent_id: string | null;
  created_by: string | null;
  created_at: string | null;
}

export type ChangeSetStatus = "proposed" | "approved" | "rejected" | "applied" | "rolled_back";

export interface ChangeSet {
  id: string;
  project_id: string;
  improver_id: string | null;
  object_id: string;
  status: ChangeSetStatus;
  risk: "low" | "medium" | "high" | null;
  created_by: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export async function fetchImproverVersions(
  opts: { projectId?: string | null; limit?: number } = {}
): Promise<ImproverVersion[]> {
  const params = new URLSearchParams({ limit: String(opts.limit ?? 50) });
  if (opts.projectId) params.set("project_id", opts.projectId);
  const data = await fetchJSON<{ improvers: ImproverVersion[] }>(`/api/improvers?${params.toString()}`);
  return data.improvers ?? [];
}

export async function fetchImproverLineage(improverId: string, depth = 50): Promise<ImproverVersion[]> {
  const data = await fetchJSON<{ improver_id: string; lineage: ImproverVersion[] }>(
    `/api/improvers/${encodeURIComponent(improverId)}/lineage?depth=${depth}`
  );
  return data.lineage ?? [];
}

export async function fetchChangeSets(
  opts: { projectId?: string | null; status?: ChangeSetStatus; limit?: number } = {}
): Promise<ChangeSet[]> {
  const params = new URLSearchParams({ limit: String(opts.limit ?? 50) });
  if (opts.projectId) params.set("project_id", opts.projectId);
  if (opts.status) params.set("status", opts.status);
  const data = await fetchJSON<{ change_sets: ChangeSet[] }>(`/api/change-sets?${params.toString()}`);
  return data.change_sets ?? [];
}
