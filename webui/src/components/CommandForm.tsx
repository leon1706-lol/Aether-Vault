"use client";

import { useState } from "react";
import { buildArgv, commandName, missingRequired, runArgv, type Command, type Result, type Values } from "@/lib/cli";
import { DataView } from "@/components/ui";

export function ResultView({ result }: { result: Result }) {
  if (result.missing) {
    return (
      <div role="alert" className="diff-warning">
        <p>{result.error}</p>
        <p>
          Install it with <code>pip install aether-vault</code>, then start the app again.
        </p>
      </div>
    );
  }
  return (
    <div>
      {result.error && (
        <p role="alert" className="diff-warning">
          {result.error}
          {result.code ? ` (exit ${result.code})` : ""}
        </p>
      )}
      {result.ok && !result.data && <p role="status" className="note">Done.</p>}
      <DataView data={result.data} />
    </div>
  );
}

/** The form of one command, generated from the manifest. */
export function CommandForm({ command, repo }: { command: Command; repo: string }) {
  const [values, setValues] = useState<Values>({});
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const missing = missingRequired(command, values);
  const argv = buildArgv(command, values);

  async function run(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setResult(await runArgv(argv, repo));
    setBusy(false);
  }

  const set = (name: string, value: string | boolean) => setValues((old) => ({ ...old, [name]: value }));

  return (
    <form onSubmit={run} className="command-form" aria-label={commandName(command)}>
      <p className="muted">{command.help}</p>
      {command.params.map((param) => {
        const label = `${param.flag ?? param.name.toUpperCase()}${param.required ? " *" : ""}`;
        if (param.type === "flag") {
          return (
            <label key={param.name} className="check">
              <input type="checkbox" checked={values[param.name] === true}
                onChange={(e) => set(param.name, e.target.checked)} />
              <span>{label}</span>
              <small>{param.help}</small>
            </label>
          );
        }
        const value = String(values[param.name] ?? "");
        return (
          <label key={param.name} className="field">
            <span>{label}</span>
            {param.type === "choice" ? (
              <select value={value} onChange={(e) => set(param.name, e.target.value)}>
                <option value="">–</option>
                {param.choices?.map((c) => <option key={c}>{c}</option>)}
              </select>
            ) : param.multiple ? (
              <textarea rows={2} value={value} placeholder="One per line"
                onChange={(e) => set(param.name, e.target.value)} />
            ) : (
              <input type={param.type === "int" || param.type === "float" ? "number" : "text"}
                step={param.type === "float" ? "any" : undefined}
                value={value} onChange={(e) => set(param.name, e.target.value)} />
            )}
            {param.help && <small>{param.help}</small>}
          </label>
        );
      })}
      <code className="command-line">av {argv.join(" ")}</code>
      <button type="submit" className="btn btn-primary" disabled={busy || missing.length > 0}>
        {busy ? "Running…" : command.destructive ? "Run (asks first)" : "Run"}
      </button>
      {result && <ResultView result={result} />}
    </form>
  );
}
