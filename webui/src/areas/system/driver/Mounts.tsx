"use client";

import { useState } from "react";
import { pickFolder } from "@/lib/tauri";
import { ask, type MountRecord } from "../data";
import { Field, Panel } from "@/ui/Panel";
import { useAction, useResource } from "@/ui/useResource";
import { EmptyState, ErrorState } from "@/ui/States";

interface Changes {
  added: string[];
  modified: string[];
  removed: string[];
}

const MODES = ["read-only", "overlay", "writeback"];
const GUARANTEES = ["on-demand", "strict", "offline", "complete"];
const LAYOUTS = ["huggingface", "comfyui", "ollama"];

export interface Start {
  repo?: string;
  ref?: string;
  diff?: string;
}

function MountForm({ start, onMounted }: { start: Start; onMounted: () => void }) {
  const [form, setForm] = useState({ repo: start.repo ?? "", ref: start.ref ?? "main", path: "", diff: start.diff ?? "", name: "",
    mode: "read-only", guarantee: "on-demand", checkpoints: "", source: "", layout: "", layoutName: "", label: "", workload: "" });
  const [flags, setFlags] = useState({ all: false, archives: false });
  const { busy, run, status } = useAction();
  const set = (key: keyof typeof form) => (value: string) => setForm((old) => ({ ...old, [key]: value }));
  const browse = async (key: "repo" | "path") => {
    const folder = await pickFolder();
    if (folder) set(key)(folder);
  };

  // One of these says what the folder shows; the others are switched off while it is filled in.
  const what = form.source ? "source" : flags.all ? "all" : form.checkpoints ? "checkpoints" : form.diff ? "diff" : "version";
  const given = (option: string, value: string) => (value ? [`--${option}=${value}`] : []);

  function mount(e: React.FormEvent) {
    e.preventDefault();
    run(async () => {
      const shown = {
        source: [`--source=${form.source}`, `--mode=${form.mode}`],
        all: [`--repo=${form.repo}`, "--all-versions"],
        checkpoints: [`--repo=${form.repo}`, `--checkpoints=${form.checkpoints}`],
        diff: [`--repo=${form.repo}`, `--diff=${form.diff}`],
        version: [`--repo=${form.repo}`, `--ref=${form.ref}`, `--mode=${form.mode}`],
      }[what];
      const extras = [...given("layout", form.layout), ...given("layout-name", form.layoutName), ...given("workload", form.workload),
        ...given("label", form.label), ...given("name", form.name), ...(flags.archives ? ["--archives"] : [])];
      await ask(["fs", "mount", ...shown, `--guarantee=${form.guarantee}`, ...extras, form.path]);
      onMounted();
      return `Mounted at ${form.path}.`;
    });
  }

  return (
    <form className="command-form" onSubmit={mount} aria-label="Mount a version">
      <Field label="Repository folder" value={form.repo} required={what !== "source"} disabled={what === "source"}
        onChange={(e) => set("repo")(e.target.value)} />
      <button type="button" className="btn btn-ghost" onClick={() => browse("repo")}>Choose repository</button>
      <Field label="Version (branch, tag or commit)" value={form.ref} disabled={what !== "version"} onChange={(e) => set("ref")(e.target.value)} />
      <Field label="Differences (A..B, optional)" value={form.diff} onChange={(e) => set("diff")(e.target.value)} />
      <Field label="Empty folder to mount at" value={form.path} required onChange={(e) => set("path")(e.target.value)} />
      <button type="button" className="btn btn-ghost" onClick={() => browse("path")}>Choose folder</button>
      <Field label="Name (optional)" value={form.name} onChange={(e) => set("name")(e.target.value)} />
      <label className="field">
        <span>Mode</span>
        <select value={form.mode} disabled={what !== "version" && what !== "source"} onChange={(e) => set("mode")(e.target.value)}>
          {MODES.map((m) => <option key={m}>{m}</option>)}
        </select>
      </label>
      <label className="field">
        <span>When data is missing</span>
        <select value={form.guarantee} onChange={(e) => set("guarantee")(e.target.value)}>
          {GUARANTEES.map((g) => <option key={g}>{g}</option>)}
        </select>
      </label>
      <details>
        <summary>More ways to show data</summary>
        <label className="field">
          <span>All branches, tags and commits</span>
          <input type="checkbox" checked={flags.all} onChange={(e) => setFlags({ ...flags, all: e.target.checked })} />
        </label>
        <Field label="Save finished checkpoints to branch" value={form.checkpoints} onChange={(e) => set("checkpoints")(e.target.value)} />
        <Field label="Data outside a repository (s3://, https://, folder)" value={form.source} onChange={(e) => set("source")(e.target.value)} />
        <label className="field">
          <span>Folder layout of an app</span>
          <select value={form.layout} onChange={(e) => set("layout")(e.target.value)}>
            <option value="">none</option>
            {LAYOUTS.map((l) => <option key={l}>{l}</option>)}
          </select>
        </label>
        <Field label="Model name in the app" value={form.layoutName} onChange={(e) => set("layoutName")(e.target.value)} />
        <label className="field">
          <span>Show .zip and .tar files as folders</span>
          <input type="checkbox" checked={flags.archives} onChange={(e) => setFlags({ ...flags, archives: e.target.checked })} />
        </label>
        <Field label="Label (key=value)" value={form.label} onChange={(e) => set("label")(e.target.value)} />
        <Field label="Workload" value={form.workload} onChange={(e) => set("workload")(e.target.value)} />
      </details>
      <button type="submit" className="btn btn-primary" disabled={busy}>Mount</button>
      {status}
    </form>
  );
}

function Overlay({ mount, onChange }: { mount: MountRecord; onChange: () => void }) {
  const changes = useResource(() => ask<Changes>(["fs", "diff", mount.path]));
  const points = useResource(() => ask<{ points: { id: number; time: number; reason: string }[] }>(["fs", "restore-point", "list", mount.path]));
  const [message, setMessage] = useState("");
  const [branch, setBranch] = useState("");
  const [into, setInto] = useState("");
  const remote = mount.repo?.includes("://");
  const { busy, run, status } = useAction();
  const all = changes.data ? [
    ...changes.data.added.map((p) => `added ${p}`),
    ...changes.data.modified.map((p) => `changed ${p}`),
    ...changes.data.removed.map((p) => `removed ${p}`),
  ] : [];
  const act = (argv: string[], done: string) => run(async () => {
    await ask(argv);
    changes.reload();
    points.reload();
    onChange();
    return done;
  });

  return (
    <div>
      {changes.error && <ErrorState message={changes.error} onRetry={changes.reload} />}
      {changes.data && !all.length && <p className="muted">No changes.</p>}
      <ul aria-label="Changes">{all.map((line) => <li key={line}>{line}</li>)}</ul>
      <Field label="Commit message" value={message} onChange={(e) => setMessage(e.target.value)} />
      <Field label="New branch (optional)" value={branch} onChange={(e) => setBranch(e.target.value)} />
      {remote && <Field label="Folder that keeps the commit (a clone of the project, or empty)" value={into}
        onChange={(e) => setInto(e.target.value)} />}
      <div className="button-row">
        <button type="button" className="btn btn-primary" disabled={busy || !all.length || !message}
          onClick={() => act(["fs", "commit", `--message=${message}`, ...(branch ? [`--branch=${branch}`] : []),
            ...(into ? [`--into=${into}`] : []), mount.path], "Committed.")}>
          Commit changes
        </button>
        <button type="button" className="btn" disabled={busy || !all.length}
          onClick={() => act(["fs", "discard", mount.path], "Discarded.")}>
          Discard {all.length} changed {all.length === 1 ? "file" : "files"}
        </button>
      </div>
      {!!points.data?.points.length && (
        <ul aria-label="Restore points">
          {points.data.points.map((p) => (
            <li key={p.id}>
              {new Date(p.time * 1000).toLocaleString()} {p.reason}{" "}
              <button type="button" className="btn btn-ghost" disabled={busy}
                onClick={() => act(["fs", "restore-point", "restore", `--point=${p.id}`, mount.path], "Restored.")}>
                Go back to point {p.id}
              </button>
            </li>
          ))}
        </ul>
      )}
      {status}
    </div>
  );
}

function FileOrigin({ mount }: { mount: MountRecord }) {
  const [file, setFile] = useState("");
  const [shown, setShown] = useState<string>("");
  const { busy, run, status } = useAction();
  const [receipt, setReceipt] = useState("");
  const show = (command: "provenance" | "why") => run(async () => {
    setShown(JSON.stringify(await ask(["fs", command, `${mount.path}/${file}`]), null, 2));
  });
  return (
    <div>
      <Field label="File in this folder" value={file} onChange={(e) => setFile(e.target.value)} />
      <div className="button-row">
        <button type="button" className="btn" disabled={busy || !file} onClick={() => show("provenance")}>Where did it come from?</button>
        <button type="button" className="btn" disabled={busy || !file} onClick={() => show("why")}>Why is it slow?</button>
      </div>
      {shown && <pre className="output">{shown}</pre>}
      <Field label="Receipt file" value={receipt} onChange={(e) => setReceipt(e.target.value)} />
      <button type="button" className="btn btn-ghost" disabled={busy || !receipt}
        onClick={() => run(async () => {
          await ask(["fs", "receipt", `--output-file=${receipt}`, mount.path]);
          return `Receipt written to ${receipt}.`;
        })}>Save proof of what was read</button>
      {status}
    </div>
  );
}

/** Active mounts and the form that makes one. */
export function Mounts({ mounts, start, onChange }: { mounts: MountRecord[]; start: Start; onChange: () => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const { busy, run, status } = useAction();
  const act = (argv: string[], done: string) => run(async () => {
    await ask(argv);
    onChange();
    return done;
  });
  const selected = mounts.find((m) => m.id === open);

  return (
    <Panel title="Mounted versions">
      {!mounts.length && <EmptyState title="Nothing is mounted" hint="Mount a version below to open it like any folder." />}
      {mounts.map((m) => {
        const unsent = (m.writeback_status?.local ?? 0) + (m.writeback_status?.unsent_commits ?? 0);
        return (
          <div key={m.id} className="button-row" data-testid={`mount-${m.id}`}>
            <span>
              <strong>{m.name || m.path}</strong> <small>{m.mode} · {m.commit?.slice(0, 12)} · {m.open_files ?? 0} open</small>
              {unsent > 0 && <small> · {unsent} not sent yet</small>}
            </span>
            <button type="button" className="btn btn-ghost" onClick={() => setOpen(open === m.id ? null : m.id)}>
              Details of {m.name || m.path}
            </button>
            {unsent > 0 && (
              <button type="button" className="btn" disabled={busy} onClick={() => act(["fs", "sync", "--wait", m.path], "Sent.")}>Send now</button>
            )}
            <button type="button" className="btn" disabled={busy} onClick={() => act(["fs", "refresh", m.path], "Refreshed.")}>Refresh</button>
            <button type="button" className="btn" disabled={busy} onClick={() => act(["fs", "unmount", m.path], "Unmounted.")}>Unmount</button>
          </div>
        );
      })}
      {selected && (
        <div aria-label="Mount details">
          {selected.mode !== "read-only" && <Overlay key={selected.id} mount={selected} onChange={onChange} />}
          <FileOrigin key={`origin-${selected.id}`} mount={selected} />
        </div>
      )}
      {status}
      <MountForm start={start} onMounted={onChange} />
    </Panel>
  );
}
