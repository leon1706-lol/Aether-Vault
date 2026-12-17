"use client";

import { useState } from "react";
import { runArgv, type Result } from "@/lib/cli";
import { ResultView } from "@/components/CommandForm";

/** The everyday loop: status, stage, commit, push, fetch, diff. */
export function WorkPanel({ repo }: { repo: string }) {
  const [message, setMessage] = useState("");
  const [paths, setPaths] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(argv: string[]) {
    setBusy(true);
    setResult(await runArgv(argv, repo));
    setBusy(false);
  }

  const files = paths.split("\n").map((p) => p.trim()).filter(Boolean);
  const button = (label: string, argv: string[], enabled = true) => (
    <button type="button" className="btn btn-ghost" disabled={busy || !repo || !enabled} onClick={() => run(argv)}>
      {label}
    </button>
  );

  return (
    <div className="command-form" aria-label="Work">
      {!repo && <p className="muted">Choose a repository folder first.</p>}
      <div className="button-row">
        {button("Status", ["status"])}
        {button("Diff", ["diff"])}
        {button("History", ["log"])}
        {button("Fetch", ["fetch", "--all"])}
        {button("Push", ["push"])}
      </div>
      <label className="field">
        <span>Files to stage</span>
        <textarea rows={2} value={paths} placeholder="One path per line" onChange={(e) => setPaths(e.target.value)} />
      </label>
      <div className="button-row">{button("Stage", ["add", "--", ...files], files.length > 0)}</div>
      <label className="field">
        <span>Commit message</span>
        <input value={message} onChange={(e) => setMessage(e.target.value)} />
      </label>
      <div className="button-row">{button("Commit", ["commit", `--message=${message}`], message.trim() !== "")}</div>
      {result && <ResultView result={result} />}
    </div>
  );
}
