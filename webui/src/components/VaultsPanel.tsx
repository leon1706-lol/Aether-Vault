"use client";

import { useEffect, useState } from "react";
import { FolderOpen, Plus } from "lucide-react";
import { fetchProjects, type Project } from "@/lib/api";
import { runArgv, type Result } from "@/lib/cli";
import { apiBase, isDesktop, isLite } from "@/lib/config";
import { folderName, forgetRepo, openedAt, recentRepos, rememberRepo } from "@/lib/recent";
import { pickFolder } from "@/lib/tauri";
import { useClientValue } from "@/hooks/useClientValue";
import { useVaultRows, type VaultFacts } from "@/hooks/useVaultRows";
import { ResultView } from "@/components/CommandForm";
import { StatusPill } from "@/components/ui";

interface Props {
  selectedProjectId: string | null;
  onOpen: (project: Project) => void;
}

const FILTERS = [["all", "All"], ["local", "Local vaults"], ["registry", "Registry projects"]] as const;

const PROBLEMS: Partial<Record<VaultFacts["state"], string>> = {
  "missing-folder": "Folder not found",
  "no-repository": "No repository here",
  "no-av": "av is not installed",
  error: "Could not be read",
};

const when = (value: string | null | undefined) => (value ? value.slice(0, 16).replace("T", " ") : "never");

/** Every place the person keeps work: local folders and the projects of the connected registry. */
export function VaultsPanel({ selectedProjectId, onOpen }: Props) {
  const desktop = useClientValue(isDesktop, false);
  const lite = useClientValue(isLite, false);
  const [folders, setFolders] = useState<string[]>([]);
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<(typeof FILTERS)[number][0]>("all");
  const [search, setSearch] = useState("");
  const [round, setRound] = useState(0);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const facts = useVaultRows(folders, round);

  useEffect(() => {
    if (isDesktop()) setFolders(recentRepos());
    if (isLite()) return;
    fetchProjects().then(setProjects, (e) => {
      setProjects([]);
      setError(e instanceof Error ? e.message : String(e));
    });
  }, []);

  const openFolder = (path: string) => {
    rememberRepo(path);
    // A full load: in the static export a client-side route change can silently fail.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/repo");
  };

  async function browse() {
    const path = await pickFolder();
    if (path) openFolder(path);
  }

  /** Runs one command that creates a repository, and opens the folder if it worked. */
  async function create(argv: string[], cwd: string, path: string) {
    setBusy(true);
    const answer = await runArgv(argv, cwd);
    setBusy(false);
    setResult(answer);
    if (!answer.ok) return;
    setFolders(rememberRepo(path));
    setRound((n) => n + 1);
  }

  async function newVault() {
    const path = await pickFolder();
    if (path) await create(["init", "--mode=local", "--yes", "--no-repl"], path, path);
  }

  async function clone(project: Project) {
    const parent = await pickFolder();
    if (!parent) return;
    const name = project.project_name;
    const separator = parent.includes("\\") ? "\\" : "/";
    await create(["clone", `--remote-url=${apiBase()}`, "--", name, name], parent, `${parent.replace(/[\\/]+$/, "")}${separator}${name}`);
  }

  const wanted = search.toLowerCase().trim();
  const localRows = filter === "registry" ? [] : folders.filter((p) => p.toLowerCase().includes(wanted));
  const registryRows = filter === "local" ? [] : (projects ?? []).filter((p) => p.project_name.toLowerCase().includes(wanted));
  const linked = (id: string | null | undefined) => projects?.find((p) => p.project_id === id)?.project_name;

  return (
    <div className="screen">
      <div className="screen-head">
        <p className="muted">Your repositories, models and experiment workspaces.</p>
        {desktop && (
          <div className="button-row">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={newVault}>
              <Plus size={14} aria-hidden="true" /> New vault
            </button>
            <button type="button" className="btn" disabled={busy} onClick={browse}>
              <FolderOpen size={14} aria-hidden="true" /> Open folder
            </button>
          </div>
        )}
      </div>

      <div className="toolbar">
        <input type="search" aria-label="Search vaults" placeholder="Search vaults" value={search}
          onChange={(e) => setSearch(e.target.value)} />
        {desktop && !lite && (
          <div className="tab-bar" role="tablist" aria-label="Kind of vault">
            {FILTERS.map(([id, name]) => (
              <button key={id} type="button" role="tab" aria-selected={filter === id}
                className={`tab-btn${filter === id ? " active" : ""}`} onClick={() => setFilter(id)}>
                {name}
              </button>
            ))}
          </div>
        )}
      </div>

      {busy && <p className="muted" role="status">Working…</p>}
      {result && !result.cancelled && <ResultView result={result} />}

      {desktop && filter !== "registry" && (
        <section aria-label="Local vaults" className="screen-section">
          <h3>Local vaults</h3>
          {!localRows.length && (
            <p className="muted">{folders.length ? "Nothing matches." : "No folder yet. Create a vault or open one."}</p>
          )}
          {localRows.length > 0 && (
            <div className="vault-list">
              {localRows.map((path) => {
                const row = facts[path] ?? { state: "loading" as const };
                const project = linked(row.projectId);
                return (
                  <article key={path} className="vault-row" aria-label={folderName(path)}>
                    <div style={{ minWidth: 0 }}>
                      <h3>
                        {folderName(path)}
                        {row.state === "ok" && (row.pending
                          ? <StatusPill tone="warn">{row.pending} pending</StatusPill>
                          : <StatusPill tone="ok">Clean</StatusPill>)}
                        {!!row.queued && <StatusPill tone="accent">{row.queued} queued</StatusPill>}
                        {PROBLEMS[row.state] && <StatusPill tone="err">{PROBLEMS[row.state]}</StatusPill>}
                        {project && <StatusPill tone="info">Linked to {project}</StatusPill>}
                      </h3>
                      <div className="path" title={path}>{path}</div>
                    </div>
                    <div className="vault-facts">
                      {row.state === "loading" && <span>Reading…</span>}
                      {row.state === "ok" && (
                        <>
                          <span>on {row.branch}</span>
                          <span>{row.last ? `${row.last.short} ${row.last.message}` : "no versions yet"}</span>
                        </>
                      )}
                      {row.problem && <span>{row.problem}</span>}
                      <span className="muted">opened {when(openedAt()[path])}</span>
                    </div>
                    <div className="button-row">
                      <button type="button" className="btn" aria-label={`Open ${folderName(path)}`} onClick={() => openFolder(path)}>
                        Open
                      </button>
                      <button type="button" className="btn btn-ghost" aria-label={`Remove ${folderName(path)} from the list`}
                        title="Only takes it off this list; no file is deleted." onClick={() => setFolders(forgetRepo(path))}>
                        Remove from list
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      )}

      {!lite && filter !== "local" && (
        <section aria-label="Registry projects" className="screen-section">
          <h3>Registry projects</h3>
          {projects === null && <p className="muted">Loading projects…</p>}
          {error && <p className="diff-warning">Failed to load projects: {error}</p>}
          {projects && !error && !registryRows.length && (
            <p className="muted">{projects.length ? "Nothing matches." : "No projects have pushed to this registry yet."}</p>
          )}
          {registryRows.length > 0 && (
            <div className="vault-list">
              {registryRows.map((p) => (
                <article key={p.project_id} className="vault-row" aria-label={p.project_name}>
                  <div style={{ minWidth: 0 }}>
                    <h3>
                      {p.project_name}
                      {p.project_id === selectedProjectId && <StatusPill tone="accent">Selected</StatusPill>}
                    </h3>
                    <div className="path">{p.project_id}</div>
                  </div>
                  <div className="vault-facts">
                    <span>{p.commit_count} version{p.commit_count === 1 ? "" : "s"}</span>
                    <span>last push {when(p.last_push)}</span>
                  </div>
                  <div className="button-row">
                    <button type="button" className="btn" aria-label={`Open ${p.project_name}`} onClick={() => onOpen(p)}>Open</button>
                    {desktop && (
                      <button type="button" className="btn btn-ghost" disabled={busy}
                        aria-label={`Get a local copy of ${p.project_name}`} onClick={() => clone(p)}>
                        Get a local copy
                      </button>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
