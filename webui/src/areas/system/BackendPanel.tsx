"use client";

import { useState } from "react";
import { runArgv, type Result } from "@/lib/cli";
import { invoke } from "@/lib/tauri";
import { ResultView } from "@/components/CommandForm";
import { useAction, useResource } from "@/ui/useResource";

const SERVICES = ["postgres", "redis", "engine"] as const;

const load = async () => ({
  running: await invoke<Record<string, boolean>>("service_status"),
  autostart: await invoke<boolean>("backend_autostart", {}),
  memory: await invoke<Record<string, string>>("service_memory"),
});

/** Desktop only: a switch for each backend service, auto-start and logs. */
export function BackendPanel() {
  const state = useResource(load);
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
              <small>{on ? "running" : "stopped"}{state.data?.memory?.[`aether-vault-${service === "postgres" ? "db" : service}`] ? `, ${state.data.memory[`aether-vault-${service === "postgres" ? "db" : service}`]} memory` : ""}</small>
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
      <p className="muted">
        The Backend menu can stop the registry when you close the app, or after 30 minutes without use. Docker Desktop and
        WSL keep memory of their own: quit Docker Desktop, or run <code>wsl --shutdown</code>, when no other containers need them.
      </p>
      {status}
      {logs && <ResultView result={logs} />}
    </div>
  );
}
