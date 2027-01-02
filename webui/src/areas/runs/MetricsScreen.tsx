"use client";

import { useEffect, useState } from "react";
import { fetchRuns, type Run } from "./data";
import { type Commit, type Ref } from "@/areas/vault/data";
import { isDesktop } from "@/lib/config";
import { invoke } from "@/lib/tauri";
import { useClientValue } from "@/hooks/useClientValue";
import { BenchmarkReport } from "@/areas/system";
import { MetricsPanel } from "./MetricsPanel";
import { CompareRunsActions } from "@/components/LocalWorkflows";
import { SubNav } from "@/ui/SubNav";

const VIEWS = [["metrics", "Metrics"], ["compare", "Compare runs"], ["benchmarks", "Benchmarks"]] as const;
export const BENCHMARK_DOCS = "https://leon1706-lol.github.io/Aether-Vault/docs/reference/cli/";

interface Props {
  commits: Commit[];
  refs: Ref;
  loading: boolean;
  error: string | null;
  projectId: string | null;
}

/** Metrics & Benchmarks. */
export function MetricsScreen({ projectId, ...metrics }: Props) {
  const [view, setView] = useState<(typeof VIEWS)[number][0]>("metrics");
  const desktop = useClientValue(isDesktop, false);
  return (
    <div className="screen">
      <SubNav label="Metrics views" views={desktop ? VIEWS : [VIEWS[0], VIEWS[2]]} value={view} onChange={setView} />
      {view === "metrics" && <MetricsPanel {...metrics} />}
      {view === "compare" && <Compare projectId={projectId} />}
      {view === "benchmarks" && (
        <>
          <BenchmarkReport />
          <Benchmarks />
        </>
      )}
    </div>
  );
}

function Compare({ projectId }: { projectId: string | null }) {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  useEffect(() => {
    let current = true;
    fetchRuns({ projectId, limit: 50 }).then((r) => current && setRuns(r), () => current && setRuns([]));
    return () => {
      current = false;
    };
  }, [projectId]);
  const toggle = (id: string) => setPicked((old) => (old.includes(id) ? old.filter((i) => i !== id) : [...old, id]));

  return (
    <div className="card screen-section">
      {runs === null && <p className="muted">Loading runs…</p>}
      {runs?.length === 0 && <p className="muted">No runs to compare yet.</p>}
      <ul>
        {runs?.map((r) => (
          <li key={r.id}>
            <label className="check">
              <input type="checkbox" aria-label={`Compare run ${r.id.slice(0, 8)}`} checked={picked.includes(r.id)} onChange={() => toggle(r.id)} />
              <span>{r.name ?? r.id.slice(0, 8)}</span>
              <small>{r.status}</small>
            </label>
          </li>
        ))}
      </ul>
      <CompareRunsActions runIds={picked} projectId={projectId} />
    </div>
  );
}

/** `av benchmark` measures this computer and is not run through the app; the report above reads what it saved. */
function Benchmarks() {
  const [copied, setCopied] = useState(false);
  return (
    <div className="card screen-section">
      <h2 className="card-title">Measure this computer</h2>
      <p>Benchmarks measure hashing, staging and transfer speed on your own computer. Run them in a terminal:</p>
      <pre className="command-line">av benchmark --save-json results.json</pre>
      <div className="button-row">
        <button type="button" className="btn" onClick={() => {
          void navigator.clipboard?.writeText("av benchmark --save-json results.json");
          setCopied(true);
        }}>
          {copied ? "Copied" : "Copy command"}
        </button>
        <a className="btn btn-ghost" href={BENCHMARK_DOCS} target="_blank" rel="noreferrer"
          onClick={(e) => {
            if (!isDesktop()) return;
            e.preventDefault();
            void invoke("open_external", { url: BENCHMARK_DOCS });
          }}>
          Read about the options
        </a>
      </div>
    </div>
  );
}
