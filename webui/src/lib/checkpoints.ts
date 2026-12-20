// Model checkpoints as the screens list them, built from commits fetched with their trees.
import type { Commit } from "@/lib/api";
import type { CheckpointRow } from "@/components/CheckpointPicker";

/** The run a version was recorded under, from its `run:<id>` tag; links are never guessed. */
export const runOf = (commit: Pick<Commit, "tags">) => commit.tags?.find((t) => t.startsWith("run:"))?.slice(4) ?? null;

const time = (commit: Commit) => (commit.timestamp ? new Date(commit.timestamp).getTime() : 0);

export const oldestFirst = (commits: Iterable<Commit>) => [...commits].sort((a, b) => time(a) - time(b));

/** One row per model file per commit, oldest first, so version numbers grow with history. */
export function checkpointRows(commits: Iterable<Commit>): CheckpointRow[] {
  return oldestFirst(commits).flatMap((commit, index) =>
    Object.entries(commit.tree ?? {})
      .filter(([, entry]) => entry.layers && entry.layers.length > 0)
      .map(([path, entry]) => ({ iteration: index + 1, commitHash: commit.hash, rel_path: path, weightHash: entry.hash }))
  );
}

export interface ModelVersion {
  commit: Commit;
  size: number;
  layers: number;
}

export interface Model {
  key: string;
  path: string;
  project: string | null;
  /** Newest first; only the versions in which the file changed. */
  versions: ModelVersion[];
}

/** Model files across the loaded history, one entry per file and project. */
export function models(commits: Commit[]): Model[] {
  const found = new Map<string, Model>();
  const last = new Map<string, string>();
  for (const commit of oldestFirst(commits)) {
    for (const [path, entry] of Object.entries(commit.tree ?? {})) {
      if (!entry.layers?.length) continue;
      const key = `${commit.project_id ?? ""}/${path}`;
      if (last.get(key) === entry.hash) continue;
      last.set(key, entry.hash);
      const model = found.get(key) ?? { key, path, project: commit.project_name ?? null, versions: [] };
      model.versions.unshift({ commit, size: entry.size, layers: entry.layers.length });
      found.set(key, model);
    }
  }
  return [...found.values()].sort((a, b) => time(b.versions[0].commit) - time(a.versions[0].commit));
}
