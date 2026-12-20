"use client";

import { useEffect, useState } from "react";
import { runArgv } from "@/lib/cli";
import { Section } from "@/components/ui";
import { DiffView, type Artifact } from "@/components/repo/Diff";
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

interface Stash {
  id: string;
  created_at: string;
  branch: string;
  message: string;
  file_count: number;
}

/** Status, staging, a preview of what the next commit records, shelved work and the commit itself. */
export function Changes({ repo, run, status, busy }: { repo: string; run: Repo["run"]; status: Status; busy?: boolean }) {
  const [message, setMessage] = useState("");
  const [metrics, setMetrics] = useState([{ name: "", value: "" }]);
  const [preview, setPreview] = useState<unknown>(null);
  const [picked, setPicked] = useState<string[]>([]);
  useEffect(() => {
    setPreview(null);
    setPicked([]);
  }, [status]);

  const toggle = (path: string) =>
    setPicked((old) => (old.includes(path) ? old.filter((p) => p !== path) : [...old, path]));
  const staged = [...status.staged, ...status.removed];
  const addable = [...status.modified, ...status.untracked];
  const pickedIn = (list: string[]) => list.filter((p) => picked.includes(p));

  async function changesOf(path: string) {
    const all = ((await runArgv(["diff", "--working"], repo)).data as { artifacts?: Artifact[] } | null)?.artifacts;
    setPreview({ artifacts: (all ?? []).filter((a) => a.path === path) });
  }

  const files = (title: string, paths: string[], label: string, argv: (path: string) => string[], compare = false) =>
    paths.length > 0 && (
      <div aria-label={title}>
        <h3>{title}</h3>
        <ul>
          {paths.map((path) => (
            <li key={path}>
              <label className="check">
                <input type="checkbox" aria-label={`Select ${path}`} checked={picked.includes(path)} onChange={() => toggle(path)} />
                <span>{path}</span>
              </label>
              {compare && (
                <button type="button" className="btn btn-ghost" aria-label={`Changes in ${path}`} onClick={() => changesOf(path)}>
                  Changes
                </button>
              )}
              <button type="button" className="btn btn-ghost" aria-label={`${label} ${path}`} disabled={busy}
                onClick={() => run(argv(path))}>
                {label}
              </button>
            </li>
          ))}
        </ul>
      </div>
    );

  const toCommit = staged.length;
  const clean = !toCommit && !addable.length && !status.deleted.length;
  const ready = !!toCommit && !!message.trim() && !busy;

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
    <div className="screen" onKeyDown={(e) => e.key === "Enter" && (e.ctrlKey || e.metaKey) && ready && commit()}>
      <Section title="Changes">
        {clean && <p className="muted">Nothing changed since the last commit.</p>}
        {files("Staged", status.staged, "Unstage", (p) => ["unstage", "--", p])}
        {files("Removed in the next commit", status.removed, "Unstage", (p) => ["unstage", "--", p])}
        {files("Modified", status.modified, "Add", (p) => ["add", "--", p], true)}
        {files("Untracked", status.untracked, "Add", (p) => ["add", "--", p])}
        {files("Deleted", status.deleted, "Remove", (p) => ["rm", "--", p])}
        <div className="button-row">
          <button type="button" className="btn btn-ghost" disabled={clean || busy} onClick={() => run(["add", "."])}>Add all</button>
          <button type="button" className="btn btn-ghost" disabled={!pickedIn(addable).length || busy}
            onClick={() => run(["add", "--", ...pickedIn(addable)])}>
            Add selected
          </button>
          <button type="button" className="btn btn-ghost" disabled={!pickedIn(staged).length || busy}
            onClick={() => run(["unstage", "--", ...pickedIn(staged)])}>
            Unstage selected
          </button>
          <button type="button" className="btn btn-ghost" disabled={!toCommit || busy} onClick={() => run(["unstage", "--", ...staged])}>
            Unstage all
          </button>
          <button type="button" className="btn btn-ghost" disabled={!toCommit}
            onClick={async () => setPreview((await runArgv(["diff", "--staged"], repo)).data)}>
            Preview what will be committed
          </button>
        </div>
        <DiffView data={preview} />
      </Section>

      <Section title="Commit">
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
          <button type="button" className="btn btn-primary" disabled={!ready} onClick={commit}>Commit</button>
          <small className="muted"><kbd>Ctrl Enter</kbd></small>
        </div>
      </Section>

      <Shelf repo={repo} run={run} status={status} busy={busy} />
    </div>
  );
}

/** `av stash`: put unfinished work aside and bring it back. */
function Shelf({ repo, run, status, busy }: { repo: string; run: Repo["run"]; status: Status; busy?: boolean }) {
  const [stashes, setStashes] = useState<Stash[]>([]);
  const [message, setMessage] = useState("");
  const [untracked, setUntracked] = useState(false);
  useEffect(() => {
    let current = true;
    runArgv(["stash", "list"], repo).then((answer) => {
      if (current) setStashes((answer.data as { stashes?: Stash[] } | null)?.stashes ?? []);
    });
    return () => {
      current = false;
    };
  }, [repo, status]);

  async function push() {
    const note = message.trim() ? [`--message=${message.trim()}`] : [];
    const answer = await run(["stash", "push", ...note, ...(untracked ? ["--include-untracked"] : [])]);
    if (answer.ok) setMessage("");
  }

  return (
    <Section title="Shelved work">
      <p className="muted">Put unfinished changes aside, work on something else, and bring them back.</p>
      <div className="button-row">
        <input aria-label="Stash note" placeholder="Note (optional)" value={message} onChange={(e) => setMessage(e.target.value)} />
        <label>
          <input type="checkbox" checked={untracked} onChange={(e) => setUntracked(e.target.checked)} /> Include new files
        </label>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={push}>Stash changes</button>
      </div>
      <ul>
        {stashes.map((s) => (
          <li key={s.id}>
            <span>{s.message || s.id} <small className="muted">{s.file_count} file(s) on {s.branch} · {s.created_at.slice(0, 16).replace("T", " ")}</small></span>
            {(["apply", "pop", "drop"] as const).map((verb) => (
              <button key={verb} type="button" className="btn btn-ghost" disabled={busy}
                aria-label={`${verb} stash ${s.id}`} onClick={() => run(["stash", verb, s.id])}>
                {verb === "apply" ? "Apply" : verb === "pop" ? "Apply and remove" : "Delete"}
              </button>
            ))}
          </li>
        ))}
      </ul>
    </Section>
  );
}
