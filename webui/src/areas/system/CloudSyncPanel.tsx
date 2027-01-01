"use client";

import { useState } from "react";
import { REPO_STORAGE_KEY, runArgv, type Result } from "@/lib/cli";
import { ResultView } from "@/components/CommandForm";

/** Desktop only: cloud sync of the chosen repository, on or off. */
export function CloudSyncPanel() {
  const [repo] = useState(() => window.localStorage.getItem(REPO_STORAGE_KEY) ?? "");
  const [result, setResult] = useState<Result | null>(null);
  if (!repo) return <p className="muted">Choose a repository on the Commands screen first.</p>;
  const run = async (action: string) => setResult(await runArgv(["cloud", action], repo));
  return (
    <div className="command-form">
      <p className="muted">Repository: {repo}. Off keeps the cloud copy and stops uploads.</p>
      <div className="button-row">
        {["status", "on", "off", "sync"].map((action) => (
          <button key={action} type="button" className="btn btn-ghost" onClick={() => run(action)}>
            Cloud {action}
          </button>
        ))}
      </div>
      {result && <ResultView result={result} />}
    </div>
  );
}
