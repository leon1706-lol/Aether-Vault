"use client";

import { useEffect, useState } from "react";
import { fetchAnomalyEvents, fetchCanaryResults } from "@/areas/evaluation/data";
import { fetchProjects, type DashboardData } from "./data";
import { fetchRuns, type Run } from "@/areas/runs/data";
import { folderName, recentRepos } from "@/lib/recent";
import { useLocalVault } from "@/hooks/useLocalVault";
import { vaultFacts, type VaultFacts } from "./useVaultRows";
import { StatsRow } from "./StatsRow";
import { CommitGraph } from "./CommitGraph";
import { CommitList } from "./CommitList";
import { BranchList } from "./BranchList";
import { MetricsChart } from "@/areas/runs";
import { StatusPill, type Tone } from "@/ui/StatusPill";

const RUN_TONES: Record<Run["status"], Tone> = { created: "info", running: "warn", completed: "ok", failed: "err" };

/** The open folder and what to do next with it. */
function CurrentVault() {
  const { desktop, repo } = useLocalVault();
  const [facts, setFacts] = useState<VaultFacts | null>(null);
  useEffect(() => {
    if (!repo) return;
    let current = true;
    vaultFacts(repo).then((found) => current && setFacts(found));
    return () => {
      current = false;
    };
  }, [repo]);

  if (!desktop) return null;
  const [advice, href, action] = !repo
    ? ["Create a vault or open a folder to start.", "/vaults", "Choose a vault"]
    : facts?.state !== "ok"
      ? ["", "/repo", "Open the repository"]
      : facts.pending
        ? [`${facts.pending} file(s) changed since the last version.`, "/repo?view=changes", "Review and commit"]
        : facts.queued
          ? [`${facts.queued} commit(s) are waiting to be sent.`, "/repo?view=sync", "Send them"]
          : ["Everything is recorded.", "/repo?view=history", "See the history"];

  return (
    <section className="card" aria-label="Current vault">
      <div className="screen-head">
        <div>
          <h2 className="card-title">
            {repo ? folderName(repo) : "No local vault open"}
            {facts?.branch && <code>{facts.branch}</code>}
          </h2>
          <p className="muted">{repo && !facts ? "Reading…" : advice}</p>
          {facts?.last && <p className="muted">Last version {facts.last.short}: {facts.last.message}</p>}
        </div>
        <a className="btn btn-primary" href={href}>{action}</a>
      </div>
    </section>
  );
}

interface Activity {
  runs: Run[];
  projects: number;
  warnings: { key: string; text: string; href: string }[];
}

async function activity(projectId: string | null): Promise<Activity> {
  const [runs, projects, canaries, anomalies] = await Promise.all([
    fetchRuns({ projectId, limit: 50 }).catch(() => []),
    fetchProjects().catch(() => []),
    fetchCanaryResults({ projectId, limit: 20 }).catch(() => []),
    fetchAnomalyEvents({ projectId, limit: 20 }).catch(() => []),
  ]);
  const warnings = [
    ...runs.filter((r) => r.status === "failed").slice(0, 3)
      .map((r) => ({ key: `run-${r.id}`, text: `Run ${r.name ?? r.id.slice(0, 8)} failed`, href: `/?tab=runs&run=${r.id}` })),
    ...canaries.filter((c) => !c.passed).slice(0, 3)
      .map((c) => ({ key: `canary-${c.id}`, text: `Canary failed for improver ${c.improver_id.slice(0, 8)}`, href: "/?tab=regression" })),
    ...anomalies.slice(-3)
      .map((a) => ({ key: `event-${a.id}`, text: `Anomaly: ${(a.payload.type ?? "unknown").replace(/_/g, " ")}`, href: "/?tab=regression" })),
  ];
  return { runs, projects: projects.length, warnings };
}

interface Props {
  data: DashboardData | null;
  loading: boolean;
  projectId: string | null;
  lite: boolean;
}

export function OverviewPanel({ data, loading, projectId, lite }: Props) {
  const [found, setFound] = useState<Activity | null>(null);
  const [local, setLocal] = useState(0);
  useEffect(() => setLocal(recentRepos().length), []);
  useEffect(() => {
    if (lite) return;
    let current = true;
    activity(projectId).then((next) => current && setFound(next));
    return () => {
      current = false;
    };
  }, [projectId, lite]);

  if (lite) {
    return (
      <div className="screen">
        <CurrentVault />
        <p className="muted">
          {local} local vault(s). <a href="/vaults">All vaults</a>
        </p>
      </div>
    );
  }

  const commits = data?.commits ?? [];
  const error = data?.error ?? null;

  return (
    <div className="screen">
      <CurrentVault />
      {found && found.warnings.length > 0 && (
        <section className="card" aria-label="Warnings">
          <h2 className="card-title">Needs attention</h2>
          <ul>
            {found.warnings.map((w) => (
              <li key={w.key}>
                <StatusPill tone="err">Warning</StatusPill> <a href={w.href}>{w.text}</a>
              </li>
            ))}
          </ul>
        </section>
      )}
      <StatsRow data={data} loading={loading} />
      {found && (
        <p className="muted">
          {local} local vault(s) · {found.projects} registry project(s) · {found.runs.length} recent run(s). <a href="/vaults">All vaults</a>
        </p>
      )}
      <div className="grid-2">
        <CommitGraph commits={commits} loading={loading} error={error} />
        <BranchList refs={data?.refs ?? {}} commits={commits} loading={loading} error={error} />
      </div>
      <div className="grid-2">
        <MetricsChart commits={commits} loading={loading} error={error} />
        <CommitList commits={commits} loading={loading} error={error} />
      </div>
      {found && found.runs.length > 0 && (
        <section className="card" aria-label="Recent runs">
          <div className="section-header">
            <h2 className="card-title">Recent runs</h2>
            {/* A full load, like every route change in the static export. */}
            {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
            <a href="/?tab=runs">All runs</a>
          </div>
          <ul>
            {found.runs.slice(0, 5).map((r) => (
              <li key={r.id} className="metric-row">
                <a href={`/?tab=runs&run=${r.id}`}>{r.name ?? r.id.slice(0, 8)}</a>
                <StatusPill tone={RUN_TONES[r.status] ?? "info"}>{r.status}</StatusPill>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
