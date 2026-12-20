"use client";

import { useState } from "react";
import { Section } from "@/components/ui";
import type { Repo } from "@/components/repo/useRepo";

export interface Branch {
  name: string;
  current: boolean;
}

/** Branches and tags: create, switch, delete, and merge with a side picked per conflicting file. */
export function Branches({ run, branches, tags, dirty }: { run: Repo["run"]; branches: Branch[]; tags: string[]; dirty: boolean }) {
  const [name, setName] = useState("");
  const [conflicts, setConflicts] = useState<string[] | null>(null);
  const [message, setMessage] = useState("");
  const [markers, setMarkers] = useState(false);

  async function merge(branch: string) {
    const note = message.trim() ? [`--message=${message.trim()}`] : [];
    const answer = await run(["merge", branch, ...note, ...(markers ? ["--markers"] : [])]);
    const found = (answer.detail as { conflicts?: string[] } | undefined)?.conflicts;
    setConflicts(found?.length ? found : null);
  }

  async function resolve(path: string, side: "--ours" | "--theirs") {
    const answer = await run(["merge", "--resolve", path, side]);
    if (answer.ok) setConflicts((answer.data as { remaining: string[] }).remaining);
  }

  async function finish(flag: "--continue" | "--abort") {
    const answer = await run(["merge", flag]);
    if (answer.ok) setConflicts(null);
  }

  // The bridge asks before a checkout; a tree with changes needs --force on top of that.
  const checkout = (branch: string) => run(["checkout", ...(dirty ? ["--force"] : []), branch]);

  return (
    <Section title="Branches and tags">
      <ul>
        {branches.map((b) => (
          <li key={b.name}>
            <span>{b.name}{b.current && " (current)"}</span>{" "}
            {!b.current && (
              <>
                <button type="button" className="btn btn-ghost" aria-label={`Switch to ${b.name}`} onClick={() => checkout(b.name)}>
                  {dirty ? "Switch (discards changes)" : "Switch"}
                </button>
                <button type="button" className="btn btn-ghost" aria-label={`Merge ${b.name}`} onClick={() => merge(b.name)}>
                  Merge into current
                </button>
                <button type="button" className="btn btn-ghost" aria-label={`Delete ${b.name}`}
                  onClick={() => window.confirm(`Delete branch ${b.name}? Its commits stay.`) && run(["branch", "--delete", b.name])}>
                  Delete
                </button>
              </>
            )}
          </li>
        ))}
      </ul>
      <div className="button-row">
        <input aria-label="Merge message" placeholder="Merge message (optional)" value={message} onChange={(e) => setMessage(e.target.value)} />
        <label>
          <input type="checkbox" checked={markers} onChange={(e) => setMarkers(e.target.checked)} /> Write conflict markers into text files
        </label>
      </div>
      {conflicts && (
        <div aria-label="Merge conflicts" className="diff-warning">
          <p>Both branches changed these files. Pick a side for each; both versions stay in history.</p>
          <ul>
            {conflicts.map((path) => (
              <li key={path}>
                <span>{path}</span>{" "}
                <button type="button" className="btn btn-ghost" aria-label={`Keep mine for ${path}`} onClick={() => resolve(path, "--ours")}>Keep mine</button>
                <button type="button" className="btn btn-ghost" aria-label={`Take theirs for ${path}`} onClick={() => resolve(path, "--theirs")}>Take theirs</button>
              </li>
            ))}
          </ul>
          <div className="button-row">
            <button type="button" className="btn btn-primary" disabled={conflicts.length > 0} onClick={() => finish("--continue")}>Commit the merge</button>
            <button type="button" className="btn btn-ghost" onClick={() => finish("--abort")}>Abort the merge</button>
          </div>
        </div>
      )}
      <div className="button-row">
        <input aria-label="New branch name" placeholder="New branch name" value={name} onChange={(e) => setName(e.target.value)} />
        <button type="button" className="btn btn-ghost" disabled={!name.trim()}
          onClick={async () => (await run(["branch", name.trim()])).ok && setName("")}>
          Create branch
        </button>
      </div>
      {tags.length > 0 && (
        <p>
          Tags:{" "}
          {tags.map((t) => (
            <button key={t} type="button" className="btn btn-ghost" aria-label={`Delete tag ${t}`} onClick={() => run(["tag", "delete", t])}>
              {t} ×
            </button>
          ))}
        </p>
      )}
    </Section>
  );
}
