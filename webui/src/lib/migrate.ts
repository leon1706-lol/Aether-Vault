// What the Migrate screen asks of `av`: every step is a command, so the screen can do nothing the CLI cannot.
import { runArgv, type Result } from "@/lib/cli";

export interface Plan {
  id: string;
  source: { platform: string; location: string };
  revisions: number;
  files: number;
  bytes: number;
  refs: string[];
  left_out: { path: string; reason: string }[];
  warnings: { message: string; item?: string }[];
  estimate?: { seconds: number[] };
  data_path?: { step: string; where: string; encrypted: boolean | null }[];
  advice?: {
    mode: string;
    why: string;
    adapter: string;
    confidence: { what: string; confidence: string; why: string }[];
    not_taken: string[];
    needs: string[];
    downtime: string;
  };
}

/** What `plan show --tree --graph --conflicts --impact` tells, asked with the plan. */
export interface Views {
  tree: Record<string, Record<string, number>>;
  graph: string;
  dependencies?: { nodes: { id: string; kind: string; name: string }[] };
  conflicts: { kind: string; name: string; reason: string }[];
  impact: { file: string; lines: number[] }[];
}

export interface Secret {
  path: string;
  line: number;
  kind: string;
}

export interface Report {
  id: string;
  state: string;
  counts: Record<string, number>;
  commits: number;
  bytes: number;
  refs: Record<string, string>;
  open: { path: string; state: string; reason: string }[];
  secrets: Secret[];
  health?: { score: number; open: number; parts?: Record<string, number> };
}

export interface Why {
  revision: string;
  state: string;
  reason: string;
  verified: boolean;
}

export interface Sides {
  files: { source: number; result: number };
  revisions: { source: number; result: number };
  refs: { source: number; result: number };
  bytes: { source: number; result: number };
  renamed: Record<string, string>;
  not_copied: string[];
}

export interface Found {
  path: string;
  source: string;
  bytes: number;
  in_av: boolean;
}

export interface Moved {
  id: string;
  state: string;
  source: { platform: string; location: string };
  bytes: number;
  revisions?: number;
  done?: number;
  failed?: number;
  retries?: number;
}

export interface Project {
  location: string;
  state: string;
  id?: string;
  error?: string;
}

/** `av --output json ...`: the data, or an error with the command's own words. */
export async function av<T>(argv: string[], cwd = ""): Promise<T> {
  const result: Result = await runArgv(argv, cwd);
  if (!result.ok) throw new Error(result.error ?? "the command failed");
  return result.data as T;
}

/** A move that stops part way still answers with its report, or with one row per project. */
export async function move(argv: string[]): Promise<{ report: Report | null; projects: Project[]; error: string }> {
  const result = await runArgv(argv, "");
  const body = (result.ok ? result.data : result.detail) as (Report & { projects?: Project[] }) | undefined;
  const error = result.ok ? "" : (result.error ?? "the command failed");
  if (body?.projects) return { report: null, projects: body.projects, error };
  if (body?.id) return { report: body, projects: [], error };
  throw new Error(error || "the command gave no report");
}

export const size = (bytes: number) =>
  bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : bytes >= 1024 ** 2
    ? `${(bytes / 1024 ** 2).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;
