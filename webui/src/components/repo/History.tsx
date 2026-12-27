"use client";

import { useState } from "react";
import { runArgv } from "@/lib/cli";
import { DataView, Section } from "@/components/ui";
import Link from "next/link";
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

interface Position {
  old: string | null;
  new: string;
  action: string;
  time: string;
}

const MODES = {
  "--soft": "Keep everything staged: only the branch moves back.",
  "--mixed": "Keep your files as they are, with nothing staged.",
  "--hard": "Make the files match that commit too. Uncommitted work is lost.",
};

/** The log, one commit's details, any two commits compared, tagging, restoring and undoing. */
export function History({ repo, run, commits, more }: { repo: string; run: Repo["run"]; commits: Commit[]; more: () => void }) {
  const [shown, setShown] = useState<unknown>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [diff, setDiff] = useState<unknown>(null);
  const [tag, setTag] = useState("");
  const [note, setNote] = useState("");
  const [file, setFile] = useState("");
  const [discard, setDiscard] = useState(false);
  const [mode, setMode] = useState<keyof typeof MODES>("--mixed");
  const [positions, setPositions] = useState<Position[] | null>(null);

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
        {one && <Link className="btn btn-ghost" href={`/driver?repo=${encodeURIComponent(repo)}&ref=${one}`}>Mount this version</Link>}
        {picked.length === 2 && (
          <Link className="btn btn-ghost" href={`/driver?repo=${encodeURIComponent(repo)}&diff=${ordered.join("..")}`}>
            Show differences as a folder
          </Link>
        )}
      </div>
      <DiffView data={diff} />
      <div className="button-row">
        <input aria-label="Tag name" placeholder="Tag name, e.g. best" value={tag} onChange={(e) => setTag(e.target.value)} />
        <input aria-label="Tag message" placeholder="Message (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
        <button type="button" className="btn btn-ghost" disabled={!one || !tag.trim()} onClick={() => run(["tag", "create", tag.trim(), one, ...(note.trim() ? [`--message=${note.trim()}`] : [])])}>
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

      <h3>Undo</h3>
      <div className="button-row">
        <button type="button" className="btn btn-ghost" disabled={!one} onClick={() => run(["revert", one])}>
          Undo the selected commit
        </button>
        <small className="muted">Records a new commit that takes its changes back; history stays.</small>
      </div>
      <div className="button-row">
        <select aria-label="Reset mode" value={mode} onChange={(e) => setMode(e.target.value as keyof typeof MODES)}>
          <option value="--soft">Soft</option>
          <option value="--mixed">Mixed</option>
          <option value="--hard">Hard</option>
        </select>
        <button type="button" className="btn btn-ghost" disabled={!one} onClick={() => run(["reset", one, mode])}>
          Move the branch to the selected commit
        </button>
        <small className="muted">{MODES[mode]}</small>
      </div>
      <div className="button-row">
        <button type="button" className="btn btn-ghost"
          onClick={async () => setPositions(((await runArgv(["reflog", "--limit=30"], repo)).data as { entries?: Position[] } | null)?.entries ?? [])}>
          Show earlier positions
        </button>
        <small className="muted">Where the branch has been, to get back after a reset.</small>
      </div>
      {positions && (
        <ul aria-label="Earlier positions">
          {!positions.length && <li className="muted">Nothing recorded yet.</li>}
          {positions.map((p, i) => (
            <li key={`${p.time}-${i}`}>
              <span><code>{p.new.slice(0, 8)}</code> {p.action} <small className="muted">{p.time.slice(0, 16).replace("T", " ")}</small></span>
              <button type="button" className="btn btn-ghost" aria-label={`Go back to ${p.new.slice(0, 8)}`}
                onClick={() => run(["reset", p.new, mode])}>
                Go back here
              </button>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
