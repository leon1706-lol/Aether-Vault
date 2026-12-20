"use client";

import { useState } from "react";
import { Section } from "@/components/ui";
import type { Repo } from "@/components/repo/useRepo";

export interface Remote {
  name: string;
  url: string;
}

/** Remotes, push, pull, fetch and what is still waiting to be sent. */
export function Sync({ run, remotes, queued }: { run: Repo["run"]; remotes: Remote[]; queued: number }) {
  const [name, setName] = useState("origin");
  const [url, setUrl] = useState("");
  const [insecure, setInsecure] = useState(false);
  const [target, setTarget] = useState("");
  const chosen = target ? [`--remote=${target}`] : [];

  async function add() {
    const exists = remotes.some((r) => r.name === name.trim());
    const answer = await run(["remote", exists ? "set-url" : "add", name.trim(), url.trim()]);
    if (!answer.ok) return;
    if (insecure) await run(["remote", "set-url", "--allow-insecure-auth", name.trim(), url.trim()]);
    setUrl("");
  }

  return (
    <Section title="Remotes and sync">
      {!remotes.length && <p className="muted">No remote yet: everything stays on this computer.</p>}
      <ul>
        {remotes.map((r) => (
          <li key={r.name}>
            <span>{r.name}: {r.url}</span>{" "}
            {r.name !== "origin" && (
              <button type="button" className="btn btn-ghost" aria-label={`Remove remote ${r.name}`} onClick={() => run(["remote", "remove", r.name])}>
                Remove
              </button>
            )}
          </li>
        ))}
      </ul>
      <div className="button-row">
        <input aria-label="Remote name" value={name} onChange={(e) => setName(e.target.value)} />
        <input aria-label="Remote URL" placeholder="https://registry.example.com" value={url} onChange={(e) => setUrl(e.target.value)} />
        <button type="button" className="btn btn-ghost" disabled={!name.trim() || !url.trim()} onClick={add}>Save remote</button>
      </div>
      <label className="check">
        <input type="checkbox" checked={insecure} onChange={(e) => setInsecure(e.target.checked)} />
        <span>Send my token over plain http to this remote</span>
        <small>Only on a network you trust: anyone on it can read the token.</small>
      </label>
      {queued > 0 && (
        <p className="diff-warning">
          {queued} commit(s) are saved here and waiting to be sent.{" "}
          <button type="button" className="btn btn-ghost" onClick={() => run(["push"])}>Retry now</button>
        </p>
      )}
      <div className="button-row">
        <select aria-label="Sync with" value={target} onChange={(e) => setTarget(e.target.value)}>
          <option value="">Default remote</option>
          {remotes.map((r) => <option key={r.name} value={r.name}>{r.name}</option>)}
        </select>
        <button type="button" className="btn btn-ghost" disabled={!remotes.length} onClick={() => run(["push", ...chosen])}>Push</button>
        <button type="button" className="btn btn-ghost" disabled={!remotes.length} onClick={() => run(["pull", ...chosen])}>Pull</button>
        <button type="button" className="btn btn-ghost" disabled={!remotes.length} onClick={() => run(["fetch", "--all", ...chosen])}>Fetch</button>
        <button type="button" className="btn btn-ghost" disabled={!remotes.length} onClick={() => run(["push", "--tags", ...chosen])}>
          Push tags
        </button>
      </div>
    </Section>
  );
}
