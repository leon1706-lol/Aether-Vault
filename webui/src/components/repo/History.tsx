"use client";

import { useState } from "react";
import { runArgv } from "@/lib/cli";
import { DataView, Section } from "@/components/ui";
import { DiffView } from "@/components/repo/Diff";
import type { Repo } from "@/components/repo/useRepo";

export interface Commit {
  hash: string;
  short: string;
  message: string;
  timestamp: string;
  tags: string[];
  metrics: Record<string, number>;
  decorations?: string[];
}

export const PAGE = 20;

/** The log, one commit's details, any two commits compared, tagging and restoring. */
export function History({ repo, run, commits, more }: { repo: string; run: Repo["run"]; commits: Commit[]; more: () => void }) {
  const [shown, setShown] = useState<unknown>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [diff, setDiff] = useState<unknown>(null);
  const [tag, setTag] = useState("");
  const [file, setFile] = useState("");
  const [discard, setDiscard] = useState(false);

  const toggle = (hash: string) =>
    setPicked((old) => (old.includes(hash) ? old.filter((h) => h !== hash) : [...old, hash].slice(-2)));
  // The log is newest first, so the later position is the base of the comparison.
  const position = (hash: string) => commits.findIndex((c) => c.hash === hash);
  const ordered = [...picked].sort((a, b) => position(b) - position(a));
  const one = picked.length === 1 ? picked[0] : "";

  return (
    <Section title="History">
      {!commits.length && <p className="muted">No commits yet.</p>}
      <ul>
        {commits.map((c) => (
          <li key={c.hash}>
            <label className="check">
              <input type="checkbox" aria-label={`Select ${c.short}`} checked={picked.includes(c.hash)} onChange={() => toggle(c.hash)} />
              <span><code>{c.short}</code> {c.message}</span>
              <small>
                {c.timestamp.slice(0, 16).replace("T", " ")}
                {Object.entries(c.metrics ?? {}).map(([k, v]) => ` · ${k}=${v}`)}
                {[...(c.decorations ?? []), ...(c.tags ?? [])].map((t) => ` · ${t}`)}
              </small>
            </label>
            <button type="button" className="btn btn-ghost" aria-label={`Details of ${c.short}`}
              onClick={async () => setShown((await runArgv(["show", c.hash], repo)).data)}>
              Details
            </button>
          </li>
        ))}
      </ul>
      {commits.length > 0 && commits.length % PAGE === 0 && (
        <button type="button" className="btn btn-ghost" onClick={more}>Show older</button>
      )}
      <DataView data={shown} />
      <div className="button-row">
        <button type="button" className="btn btn-ghost" disabled={picked.length !== 2}
          onClick={async () => setDiff((await runArgv(["diff", ...ordered], repo)).data)}>
          Compare the two selected
        </button>
      </div>
      <DiffView data={diff} />
      <div className="button-row">
        <input aria-label="Tag name" placeholder="Tag name, e.g. best" value={tag} onChange={(e) => setTag(e.target.value)} />
        <button type="button" className="btn btn-ghost" disabled={!one || !tag.trim()} onClick={() => run(["tag", "create", tag.trim(), one])}>
          Tag the selected commit
        </button>
      </div>
      <div className="button-row">
        <input aria-label="File to restore" placeholder="File to restore (empty: everything)" value={file} onChange={(e) => setFile(e.target.value)} />
        <label>
          <input type="checkbox" checked={discard} onChange={(e) => setDiscard(e.target.checked)} /> Discard uncommitted changes
        </label>
        <button type="button" className="btn btn-ghost" disabled={!one}
          onClick={() => run(["restore", `--source=${one}`, ...(discard ? ["--force"] : []), "--", file.trim() || "."])}>
          Restore from the selected commit
        </button>
      </div>
    </Section>
  );
}
