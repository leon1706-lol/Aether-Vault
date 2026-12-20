"use client";

import { useEffect, useState } from "react";
import { runArgv } from "@/lib/cli";
import { Section } from "@/components/ui";
import { DiffView } from "@/components/repo/Diff";
import type { Repo } from "@/components/repo/useRepo";

export interface Status {
  branch: string;
  staged: string[];
  modified: string[];
  deleted: string[];
  untracked: string[];
  removed: string[];
  queued: number;
}

/** Status, staging, a preview of what the next commit records, and the commit itself. */
export function Changes({ repo, run, status }: { repo: string; run: Repo["run"]; status: Status }) {
  const [message, setMessage] = useState("");
  const [metrics, setMetrics] = useState([{ name: "", value: "" }]);
  const [preview, setPreview] = useState<unknown>(null);
  useEffect(() => setPreview(null), [status]);

  const files = (title: string, paths: string[], label: string, argv: (path: string) => string[]) =>
    paths.length > 0 && (
      <div aria-label={title}>
        <h3>{title}</h3>
        <ul>
          {paths.map((path) => (
            <li key={path}>
              <span>{path}</span>{" "}
              <button type="button" className="btn btn-ghost" aria-label={`${label} ${path}`} onClick={() => run(argv(path))}>
                {label}
              </button>
            </li>
          ))}
        </ul>
      </div>
    );

  const toCommit = status.staged.length + status.removed.length;
  const clean = !toCommit && !status.modified.length && !status.deleted.length && !status.untracked.length;

  async function commit() {
    const flags = metrics
      .filter((m) => m.name.trim() && m.value.trim())
      .flatMap((m) => ["--metric", `${m.name.trim()}=${m.value.trim()}`]);
    const answer = await run(["commit", `--message=${message}`, ...flags]);
    if (answer.ok) {
      setMessage("");
      setMetrics([{ name: "", value: "" }]);
    }
  }

  const edit = (index: number, key: "name" | "value", value: string) =>
    setMetrics((old) => old.map((m, i) => (i === index ? { ...m, [key]: value } : m)));

  return (
    <Section title="Changes">
      {clean && <p className="muted">Nothing changed since the last commit.</p>}
      {files("Staged", status.staged, "Unstage", (p) => ["unstage", "--", p])}
      {files("Removed in the next commit", status.removed, "Unstage", (p) => ["unstage", "--", p])}
      {files("Modified", status.modified, "Add", (p) => ["add", "--", p])}
      {files("Untracked", status.untracked, "Add", (p) => ["add", "--", p])}
      {files("Deleted", status.deleted, "Remove", (p) => ["rm", "--", p])}
      <div className="button-row">
        <button type="button" className="btn btn-ghost" disabled={clean} onClick={() => run(["add", "."])}>Add all</button>
        <button type="button" className="btn btn-ghost" disabled={!toCommit}
          onClick={async () => setPreview((await runArgv(["diff", "--staged"], repo)).data)}>
          Preview what will be committed
        </button>
      </div>
      <DiffView data={preview} />
      <label className="field">
        <span>Commit message</span>
        <input value={message} onChange={(e) => setMessage(e.target.value)} />
      </label>
      {metrics.map((metric, i) => (
        <div className="button-row" key={i}>
          <input aria-label={`Metric name ${i + 1}`} placeholder="Metric, e.g. val_loss" value={metric.name}
            onChange={(e) => edit(i, "name", e.target.value)} />
          <input aria-label={`Metric value ${i + 1}`} placeholder="Value" value={metric.value}
            onChange={(e) => edit(i, "value", e.target.value)} />
        </div>
      ))}
      <div className="button-row">
        <button type="button" className="btn btn-ghost" onClick={() => setMetrics((m) => [...m, { name: "", value: "" }])}>
          Add metric
        </button>
        <button type="button" className="btn btn-primary" disabled={!toCommit || !message.trim()} onClick={commit}>Commit</button>
      </div>
    </Section>
  );
}
