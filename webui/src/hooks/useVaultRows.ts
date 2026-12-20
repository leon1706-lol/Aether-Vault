"use client";

import { useEffect, useState } from "react";
import { runArgv, type Result } from "@/lib/cli";

export interface VaultFacts {
  state: "loading" | "ok" | "missing-folder" | "no-repository" | "no-av" | "error";
  branch?: string;
  pending?: number;
  queued?: number;
  last?: { short: string; message: string; timestamp: string } | null;
  projectId?: string | null;
  problem?: string | null;
}

type Status = Record<"staged" | "modified" | "deleted" | "removed" | "untracked", string[]> & { branch: string; queued: number };

function failure(status: Result): VaultFacts {
  // `av` itself answered just before, so "not found" here means the folder, not the tool.
  if (status.missing) return { state: "missing-folder" };
  if (status.code === 10) return { state: "no-repository" };
  return { state: "error", problem: status.error };
}

export async function vaultFacts(path: string): Promise<VaultFacts> {
  const status = await runArgv(["status"], path);
  if (!status.ok) return failure(status);
  const [log, config] = await Promise.all([runArgv(["log", "--limit=1"], path), runArgv(["config"], path)]);
  const found = status.data as Status;
  return {
    state: "ok",
    branch: found.branch,
    pending: found.staged.length + found.modified.length + found.deleted.length + found.removed.length + found.untracked.length,
    queued: found.queued,
    last: (log.data as { commits?: NonNullable<VaultFacts["last"]>[] } | null)?.commits?.[0] ?? null,
    projectId: (config.data as { project_id?: string } | null)?.project_id ?? null,
  };
}

const AT_ONCE = 3;

/** The facts of each folder, a few at a time so a long list does not start dozens of processes. */
export function useVaultRows(paths: string[], round: number): Record<string, VaultFacts> {
  const [facts, setFacts] = useState<Record<string, VaultFacts>>({});

  useEffect(() => {
    let current = true;
    const waiting = [...paths];
    (async () => {
      if (!waiting.length) return;
      const av = await runArgv(["edition"], "");
      const worker = async () => {
        for (let path = waiting.shift(); path !== undefined && current; path = waiting.shift()) {
          const found: VaultFacts = av.missing ? { state: "no-av" } : await vaultFacts(path);
          const key = path;
          if (current) setFacts((old) => ({ ...old, [key]: found }));
        }
      };
      await Promise.all(Array.from({ length: AT_ONCE }, worker));
    })();
    return () => {
      current = false;
    };
  }, [paths, round]);

  return facts;
}
