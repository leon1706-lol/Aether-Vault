"use client";

import { useEffect, useMemo, useState } from "react";
import { fetchCommitsWithLayers, formatBytes, shortHash, type Commit } from "@/lib/api";
import { models, runOf, type Model } from "@/lib/checkpoints";
import { DataTable, DetailPanel } from "@/components/ui";
import { EmptyState, ErrorState } from "@/components/States";

interface Props {
  projectId: string | null;
  onCompareWeights: (olderHash: string, newerHash: string, path: string) => void;
}

const day = (commit: Commit) => commit.timestamp?.slice(0, 16).replace("T", " ") ?? "";

/** Models & Checkpoints: every model file in the recent history and its versions. */
export function ModelsPanel({ projectId, onCompareWeights }: Props) {
  const [commits, setCommits] = useState<Commit[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    setCommits(null);
    setError(null);
    fetchCommitsWithLayers(100, projectId).then(
      (found) => current && setCommits(found),
      (e) => current && setError(e instanceof Error ? e.message : String(e))
    );
    return () => {
      current = false;
    };
  }, [projectId]);

  const found = useMemo(() => models(commits ?? []), [commits]);
  const model = found.find((m) => m.key === picked);

  if (error) return <ErrorState message={error} />;
  if (!commits) return <div className="loading-overlay"><div className="spinner" />Loading models…</div>;
  if (!found.length) {
    return <EmptyState title="No model checkpoints yet" hint="Commit a model file, such as .safetensors, to see it here." />;
  }

  return (
    <div className={`split${model ? " open" : ""}`}>
      <div className="card">
        <div className="section-header">
          <h2 className="card-title">Models & Checkpoints</h2>
          <span className="section-count">{found.length}</span>
        </div>
        <DataTable<Model>
          label="Models"
          filter="Search models"
          rows={found}
          rowKey={(m) => m.key}
          selected={picked}
          onSelect={(m) => setPicked(m.key)}
          columns={[
            { key: "path", label: "Model file", value: (m) => m.path },
            { key: "project", label: "Project", value: (m) => m.project ?? "—" },
            { key: "versions", label: "Versions", value: (m) => m.versions.length },
            { key: "size", label: "Size", value: (m) => m.versions[0].size, render: (m) => formatBytes(m.versions[0].size) },
            { key: "layers", label: "Layers", value: (m) => m.versions[0].layers },
            { key: "changed", label: "Changed", value: (m) => day(m.versions[0].commit) },
          ]}
        />
        <p className="diff-truncate-notice">From the {commits.length} most recent versions.</p>
      </div>
      {model && (
        <DetailPanel title={model.path} onClose={() => setPicked(null)}>
          <ul className="commit-list">
            {model.versions.map((v, i) => {
              const run = runOf(v.commit);
              const previous = model.versions[i + 1];
              return (
                <li key={v.commit.hash} className="commit-item">
                  <div className="commit-body">
                    <div className="commit-message">{v.commit.message}</div>
                    <div className="commit-meta">
                      <a className="commit-hash" href={`/?tab=commits&v=${v.commit.hash}`}>{shortHash(v.commit.hash)}</a>
                      <span className="commit-time">{day(v.commit)}</span>
                      <span className="commit-time">{formatBytes(v.size)} · {v.layers} layers</span>
                      {run && <a href={`/?tab=runs&run=${encodeURIComponent(run)}`}>run {run.slice(0, 8)}</a>}
                    </div>
                    {previous && (
                      <button type="button" className="btn btn-ghost"
                        aria-label={`Compare ${shortHash(v.commit.hash)} with previous`}
                        onClick={() => onCompareWeights(previous.commit.hash, v.commit.hash, model.path)}>
                        Compare with previous
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </DetailPanel>
      )}
    </div>
  );
}
