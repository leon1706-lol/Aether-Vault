"use client";

import { useEffect, useState } from "react";
import { change, formatMeasure, parseReport, REGRESSION_RATIO, type Report } from "@/lib/benchmarkReport";
import { StatusPill } from "@/components/ui";

export const REPORT_STORAGE_KEY = "av.benchmarkReport";

function stored(): Report | null {
  try {
    const saved = JSON.parse(window.localStorage.getItem(REPORT_STORAGE_KEY) ?? "null");
    return Array.isArray(saved?.measures) ? saved : null;
  } catch {
    return null;
  }
}

function OpenFile({ label, onReport, onBad }: { label: string; onReport: (r: Report) => void; onBad: (file: string) => void }) {
  return (
    <label className="btn file-button">
      {label}
      <input type="file" accept=".json,application/json" aria-label={label}
        onChange={async (e) => {
          const file = e.target.files?.[0];
          e.target.value = ""; // the same file can be chosen again
          if (!file) return;
          const report = parseReport(file.name, await file.text());
          if (report) onReport(report);
          else onBad(file.name);
        }} />
    </label>
  );
}

/** Saved benchmark results of this computer, optionally against an earlier run. The files never leave the app. */
export function BenchmarkReport() {
  const [report, setReport] = useState<Report | null>(null);
  const [earlier, setEarlier] = useState<Report | null>(null);
  const [bad, setBad] = useState<string | null>(null);
  useEffect(() => setReport(stored()), []);

  function show(next: Report | null) {
    setReport(next);
    setEarlier(null);
    setBad(null);
    if (next) window.localStorage.setItem(REPORT_STORAGE_KEY, JSON.stringify(next));
    else window.localStorage.removeItem(REPORT_STORAGE_KEY);
  }

  const groups = [...new Set(report?.measures.map((m) => m.group))];
  const slower = report?.measures.filter((m) => (change(m, earlier) ?? 0) > REGRESSION_RATIO).length ?? 0;
  const limits = !!report?.measures.some((m) => m.limit !== undefined);

  return (
    <div className="card screen-section">
      <h2 className="card-title">Your results</h2>
      <div className="button-row">
        <OpenFile label="Open a report" onReport={show} onBad={setBad} />
        {report && (
          <>
            <OpenFile label="Compare with an earlier one" onReport={(r) => { setEarlier(r); setBad(null); }} onBad={setBad} />
            <button type="button" className="btn btn-ghost" onClick={() => show(null)}>Close report</button>
          </>
        )}
      </div>
      {bad && <p className="diff-warning" role="alert">{bad} is not a benchmark report.</p>}
      {!report && <p className="muted">Open the file written by <code>av benchmark --save-json results.json</code> to read it here.</p>}
      {report && (
        <>
          <p className="muted">
            {report.file}{report.machine && ` · ${report.machine}`}
            {earlier && ` · compared with ${earlier.file}: ${slower ? `${slower} slower or larger` : "nothing got worse"}`}
          </p>
          {groups.map((group) => (
            <table key={group} className="report-table" aria-label={group}>
              <caption>{group}</caption>
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  <th scope="col">Result</th>
                  {limits && <th scope="col">Limit</th>}
                  {earlier && <th scope="col">Against earlier</th>}
                </tr>
              </thead>
              <tbody>
                {report.measures.filter((m) => m.group === group).map((m) => {
                  const ratio = change(m, earlier);
                  return (
                    <tr key={m.name}>
                      <th scope="row">{m.name}</th>
                      <td>
                        {formatMeasure(m.value, m.unit)}
                        {m.limit !== undefined && m.value > m.limit && <StatusPill tone="err">Over limit</StatusPill>}
                      </td>
                      {limits && <td>{m.limit === undefined ? "–" : formatMeasure(m.limit, m.unit)}</td>}
                      {earlier && (
                        <td>
                          {ratio === null ? "–" : `${ratio.toFixed(2)}×`}
                          {ratio !== null && ratio > REGRESSION_RATIO && <StatusPill tone="err">Worse</StatusPill>}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ))}
          <p className="muted">Lower is better for every row.</p>
        </>
      )}
    </div>
  );
}
