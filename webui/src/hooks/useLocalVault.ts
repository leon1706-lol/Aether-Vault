"use client";

import { useEffect, useState } from "react";
import { REPO_STORAGE_KEY, runArgv } from "@/lib/cli";
import { isDesktop, isLite } from "@/lib/config";
import { folderName } from "@/lib/recent";

export interface LocalVault {
  desktop: boolean;
  lite: boolean;
  repo: string;
  /** The registry project this folder belongs to, from `av config`; null until known. */
  projectId: string | null;
  branch: string | null;
}

const EMPTY: LocalVault = { desktop: false, lite: false, repo: "", projectId: null, branch: null };

/** The folder the app is working in; in a browser there is none. */
export function useLocalVault(): LocalVault {
  const [vault, setVault] = useState<LocalVault>(EMPTY);

  useEffect(() => {
    if (!isDesktop()) return;
    let current = true;
    const repo = window.localStorage.getItem(REPO_STORAGE_KEY) ?? "";
    const base = { desktop: true, lite: isLite(), repo, projectId: null, branch: null };
    setVault(base);
    if (!repo) return;
    Promise.all([runArgv(["config"], repo), runArgv(["branch"], repo)]).then(([config, branches]) => {
      if (!current) return;
      const found = (branches.data as { branches?: { name: string; current: boolean }[] } | null)?.branches;
      setVault({
        ...base,
        projectId: (config.data as { project_id?: string } | null)?.project_id ?? null,
        branch: found?.find((b) => b.current)?.name ?? null,
      });
    });
    return () => {
      current = false;
    };
  }, []);

  return vault;
}

/**
 * Why an action may not run in the local folder for this registry project, or null when it may. A row with a project
 * must belong to the folder's own project, so nothing lands in the wrong one.
 */
export function vaultBlock(vault: LocalVault, projectId?: string | null): string | null {
  if (!vault.repo) return "Open a local vault first.";
  if (projectId && vault.projectId !== projectId) {
    return `The open folder ${folderName(vault.repo)} is not linked to this registry project.`;
  }
  return null;
}
