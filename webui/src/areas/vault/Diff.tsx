"use client";

export interface Artifact {
  path: string;
  status: string;
  size_before: number;
  size_after: number;
  stored_new_bytes: number;
  reused_pct: number;
  renamed_from?: string;
  text_diff?: string;
  first_difference?: number | null;
  tensors?: Record<"changed" | "added" | "removed", { name: string }[]>;
}

export const bytes = (n: number) =>
  n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : n >= 1e3 ? `${(n / 1e3).toFixed(1)} kB` : `${n} B`;

const KINDS = ["changed", "added", "removed"] as const;

/** `av diff` as tables: files, sizes, what was reused, which tensors moved. */
export function DiffView({ data }: { data: unknown }) {
  const artifacts = (data as { artifacts?: Artifact[] } | null)?.artifacts;
  if (!artifacts) return null;
  if (!artifacts.length) return <p className="muted">No differences.</p>;
  return (
    <div aria-label="Comparison">
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr><th>File</th><th>Change</th><th>Size</th><th>Newly stored</th><th>Reused</th></tr>
          </thead>
          <tbody>
            {artifacts.map((a) => (
              <tr key={a.path}>
                <td>{a.renamed_from ? `${a.renamed_from} → ${a.path}` : a.path}</td>
                <td>{a.status}</td>
                <td>{bytes(a.size_before)} → {bytes(a.size_after)}</td>
                <td>{bytes(a.stored_new_bytes)}</td>
                <td>{Math.round(a.reused_pct * 100)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {artifacts.map((a) => (
        <div key={a.path}>
          {a.tensors && KINDS.filter((k) => a.tensors![k].length).map((k) => (
            <p key={k} className="muted">{a.path}: {k} tensors {a.tensors![k].map((t) => t.name).join(", ")}</p>
          ))}
          {a.text_diff && <pre className="output">{a.text_diff}</pre>}
          {!a.tensors && !a.text_diff && a.first_difference != null && (
            <p className="muted">{a.path}: first differing byte {a.first_difference}</p>
          )}
        </div>
      ))}
    </div>
  );
}
