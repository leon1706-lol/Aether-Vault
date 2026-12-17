"use client";

import { useState } from "react";
import { runArgv, type Result } from "@/lib/cli";
import { invoke } from "@/lib/tauri";
import { ResultView } from "@/components/CommandForm";
import { useAction, useLoad } from "@/components/ui";

const SERVICES = ["postgres", "redis", "engine"] as const;

const load = async () => ({
  running: await invoke<Record<string, boolean>>("service_status"),
  autostart: await invoke<boolean>("backend_autostart", {}),
});

/** Desktop only: a switch for each backend service, auto-start and logs. */
export function BackendPanel() {
  const state = useLoad(load);
  const [logs, setLogs] = useState<Result | null>(null);
  const { busy, run, status } = useAction();

  function flip(service: string, on: boolean) {
    return run(async () => {
      const ok = await invoke<boolean>("service_set", { service, on });
      state.reload();
      if (!ok) throw new Error(`Docker could not ${on ? "start" : "stop"} ${service}.`);
    });
  }

  return (
    <div className="command-form">
      {state.error && <p role="alert" className="diff-warning">{state.error}</p>}
      {SERVICES.map((service) => {
        const on = state.data?.running[service] === true;
        return (
          <div key={service} className="button-row">
            <label className="check">
              <input type="checkbox" role="switch" checked={on} disabled={busy || !state.data}
                onChange={() => flip(service, !on)} />
              <span>{service}</span>
              <small>{on ? "running" : "stopped"}</small>
            </label>
            <button type="button" className="btn btn-ghost" onClick={async () => setLogs(await runArgv(["backend", "logs", service], ""))}>
              Logs of {service}
            </button>
          </div>
        );
      })}
      <label className="check">
        <input type="checkbox" checked={state.data?.autostart === true} disabled={!state.data}
          onChange={(e) => {
            const value = e.target.checked;
            run(async () => {
              await invoke("backend_autostart", { value });
              state.reload();
            });
          }} />
        <span>Start the backend with the app</span>
      </label>
      {status}
      {logs && <ResultView result={logs} />}
    </div>
  );
}
