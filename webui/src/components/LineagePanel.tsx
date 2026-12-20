"use client";

import { useEffect, useState } from "react";
import {
  fetchChangeSets, fetchCommits, fetchImproverVersions, fetchRuns, shortHash,
  type ChangeSet, type Commit, type ImproverVersion, type Run,
} from "@/lib/api";
import { runOf } from "@/lib/checkpoints";
import { lineageChain } from "@/lib/runDetail";
import { CommitGraph } from "@/components/CommitGraph";
import { DetailPanel, SubNav } from "@/components/ui";
import { ErrorState } from "@/components/States";

const VIEWS = [["versions", "Versions"], ["runs", "Runs"], ["improver", "Improver"]] as const;
type View = (typeof VIEWS)[number][0];

interface Node {
  id: string;
  title: string;
  note: string;
}

interface Loaded {
  commits: Commit[];
  runs: Run[];
  improvers: ImproverVersion[];
  changes: ChangeSet[];
}

const parentsOf = (c: Commit) => c.parents ?? (c.parent_hash ? [c.parent_hash] : []);

/** Lineage: where a version, run or improver came from and what grew out of it. */
export function LineagePanel({ projectId }: { projectId: string | null }) {
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<View>("versions");
  const [picked, setPicked] = useState<string | null>(null);

  useEffect(() => {
    const asked = new URLSearchParams(window.location.search).get("v");
    if (asked) setPicked(asked);
  }, []);

  useEffect(() => {
    let current = true;
    setData(null);
    setError(null);
    Promise.all([
      fetchCommits(100, projectId),
      fetchRuns({ projectId, limit: 100 }),
      fetchImproverVersions({ projectId }),
      fetchChangeSets({ projectId, limit: 100 }),
    ]).then(
      ([commits, runs, improvers, changes]) => current && setData({ commits, runs, improvers, changes }),
      (e) => current && setError(e instanceof Error ? e.message : String(e))
    );
    return () => {
      current = false;
    };
  }, [projectId]);

  if (error) return <ErrorState message={error} />;
  if (!data) return <div className="loading-overlay"><div className="spinner" />Loading lineage…</div>;

  const nodes: Node[] =
    view === "versions"
      ? data.commits.map((c) => ({ id: c.hash, title: c.message, note: shortHash(c.hash) }))
      : view === "runs"
        ? data.runs.map((r) => ({ id: r.id, title: r.name ?? r.id.slice(0, 8), note: r.status }))
        : data.improvers.map((v) => ({ id: v.id, title: v.id.slice(0, 8), note: v.created_by ?? "unknown" }));

  const show = (next: View) => {
    setView(next);
    setPicked(null);
  };

  const links = picked ? connected(view, picked, data) : [];

  return (
    <div className="screen">
      <SubNav label="Lineage views" views={VIEWS} value={view} onChange={show} />
      {view === "versions" && <CommitGraph commits={data.commits} loading={false} error={null} />}
      <div className={`split${picked ? " open" : ""}`}>
        <div className="card">
          {!nodes.length && <p className="muted">Nothing recorded yet.</p>}
          <ul>
            {nodes.map((node) => (
              <li key={node.id}>
                <button type="button" className="nav-item" aria-current={node.id === picked} onClick={() => setPicked(node.id)}>
                  <code>{node.note}</code>
                  <span className="nav-label">{node.title}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
        {picked && (
          <DetailPanel title="Connections" onClose={() => setPicked(null)}>
            {!links.length && <p className="muted">Nothing else is recorded as connected to this.</p>}
            <dl className="data-list">
              {links.map((link) => (
                <div key={`${link.kind}-${link.id}`}>
                  <dt>{link.kind}</dt>
                  <dd>{link.href ? <a href={link.href}>{link.label}</a> : link.label}</dd>
                </div>
              ))}
            </dl>
          </DetailPanel>
        )}
      </div>
    </div>
  );
}

interface Link {
  kind: string;
  id: string;
  label: string;
  href?: string;
}

/** Only recorded relations: parents, `run:` tags, parent runs and improver parents. */
function connected(view: View, id: string, data: Loaded): Link[] {
  const version = (hash: string, kind: string): Link => {
    const found = data.commits.find((c) => c.hash === hash);
    return { kind, id: hash, label: `${shortHash(hash)} ${found?.message ?? ""}`, href: `/?tab=commits&v=${hash}` };
  };
  const run = (runId: string, kind: string): Link => {
    const found = data.runs.find((r) => r.id === runId);
    return { kind, id: runId, label: found?.name ?? runId.slice(0, 8), href: `/?tab=runs&run=${encodeURIComponent(runId)}` };
  };
  if (view === "versions") {
    const commit = data.commits.find((c) => c.hash === id);
    if (!commit) return [];
    const recorded = runOf(commit);
    return [
      ...parentsOf(commit).map((p) => version(p, "Parent")),
      ...data.commits.filter((c) => parentsOf(c).includes(id)).map((c) => version(c.hash, "Child")),
      ...(recorded ? [run(recorded, "Run")] : []),
    ];
  }
  if (view === "runs") {
    return [
      ...lineageChain(data.runs, id).slice(1).map((r) => run(r.id, "Ancestor run")),
      ...data.runs.filter((r) => r.parent_run_id === id).map((r) => run(r.id, "Child run")),
      ...data.commits.filter((c) => runOf(c) === id).map((c) => version(c.hash, "Version")),
    ];
  }
  const improver = (other: string, kind: string): Link => ({ kind, id: other, label: other.slice(0, 8) });
  const self = data.improvers.find((v) => v.id === id);
  return [
    ...(self?.parent_id ? [improver(self.parent_id, "Parent")] : []),
    ...data.improvers.filter((v) => v.parent_id === id).map((v) => improver(v.id, "Child")),
    ...data.changes.filter((c) => c.improver_id === id).map((c) => ({ kind: `Self-edit (${c.status})`, id: c.id, label: c.id.slice(0, 8) })),
  ];
}
