"use client";

import { useCallback, useState } from "react";
import { runArgv, type Result } from "@/lib/cli";

/** Runs `av` in one folder, keeps the last answer and tells the screen to reload after anything that changed it. */
export function useRepo(repo: string, changed: () => void) {
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const run = useCallback(
    async (argv: string[]) => {
      setBusy(true);
      const answer = await runArgv(argv, repo);
      setResult(answer);
      setBusy(false);
      changed();
      return answer;
    },
    [repo, changed]
  );
  return { run, result, busy };
}

export type Repo = ReturnType<typeof useRepo>;
