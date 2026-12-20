"use client";

import { useState } from "react";
import type { Result } from "@/lib/cli";
import { folderName } from "@/lib/recent";
import { useLocalVault, vaultBlock } from "@/hooks/useLocalVault";
import { ResultView } from "@/components/CommandForm";
import { useRepo, type Repo } from "@/components/repo/useRepo";

interface Props {
  title: string;
  /** The registry project of the row being acted on; the open folder has to belong to it. */
  projectId?: string | null;
  onDone?: () => void;
  children: (run: Repo["run"], busy: boolean, result: Result | null) => React.ReactNode;
}

/**
 * AV Main actions on a registry screen. They run `av` in the open local folder, so they are not offered in a browser or
 * in AV Lite, and are off when that folder is not linked to the same project.
 */
export function LocalActions({ title, projectId, onDone, children }: Props) {
  const vault = useLocalVault();
  const [, setRound] = useState(0);
  const { run, result, busy } = useRepo(vault.repo, () => {
    setRound((n) => n + 1);
    onDone?.();
  });
  if (!vault.desktop || vault.lite) return null;
  const blocked = vaultBlock(vault, projectId);

  return (
    <section className="screen-section local-actions" aria-label={title}>
      <h3>{title}</h3>
      {blocked ? (
        <p className="muted">
          {blocked} <a href="/vaults">Vaults</a>
        </p>
      ) : (
        <>
          <p className="muted">Runs in the folder {folderName(vault.repo)}.{busy && " Working…"}</p>
          {children(run, busy, result)}
          {result && <ResultView result={result} />}
        </>
      )}
    </section>
  );
}
