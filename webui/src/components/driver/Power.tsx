"use client";

import { ask, situation, SITUATION_TEXT, gigabytes, type DriverModule, type DriverStatus } from "@/lib/driver";
import { Section, StatusPill, useAction, useLoad } from "@/components/ui";

const PROFILES = ["minimal", "balanced", "performance"];
const VERIFY = ["always", "session", "stamp", "tuned"];

/** The switch, the modules and the limits. */
export function Power({ status, modules, onChange }: { status: DriverStatus; modules: DriverModule[]; onChange: () => void }) {
  const { busy, run, status: note } = useAction();
  const quiet = useLoad(() => ask<{ mode: string; active: boolean; reasons: string[] }>(["quiet", "status"]));
  const now = situation(status);
  const act = (argv: string[], done = "") => run(async () => {
    await ask(argv);
    onChange();
    quiet.reload();
    return done;
  });

  return (
    <Section title="State">
      <p>
        <StatusPill tone={now === "working" ? "ok" : now === "off" ? "warn" : "info"}>{now}</StatusPill> {SITUATION_TEXT[now]}
      </p>
      {status.safe_mode?.safe && (
        <p role="alert" className="diff-warning">
          Safe mode: {status.safe_mode.reason}. Only read-only mounts work.{" "}
          <button type="button" className="btn" disabled={busy} onClick={() => act(["driver", "safe-mode", "leave"])}>Leave safe mode</button>
        </p>
      )}
      {now === "missing" ? (
        <button type="button" className="btn btn-primary" disabled={busy}
          onClick={() => run(async () => {
            await ask(["driver", "install"]);
            await ask(["driver", "enable"]);
            await ask(["driver", "enable", "fs"]);
            onChange();
          })}>
          Install and enable
        </button>
      ) : (
        <label className="check">
          <input type="checkbox" role="switch" checked={!status.off} disabled={busy}
            onChange={() => act(["driver", status.off ? "on" : "off"])} />
          <span>AV Driver</span>
        </label>
      )}
      <label className="check">
        <span>Quiet mode</span>
        <select aria-label="Quiet mode" value={quiet.data?.mode ?? "auto"} disabled={busy || !quiet.data}
          onChange={(e) => act(["quiet", e.target.value])}>
          <option value="auto">Automatic</option>
          <option value="on">On</option>
          <option value="off">Off</option>
        </select>
        <small>{quiet.data?.active ? `active: ${quiet.data.reasons.join(", ") || "switched on"}` : "not active"}</small>
      </label>
      {now !== "missing" && !status.off && (
        <>
          <h3>Modules</h3>
          {modules.map((m) => (
            <label key={m.name} className="check">
              <input type="checkbox" checked={m.enabled} disabled={busy || m.required}
                onChange={() => act(["driver", m.enabled ? "disable" : "enable", m.name])} />
              <span>{m.title}</span>
            </label>
          ))}
          <h3>Limits</h3>
          <label className="check">
            <span>Profile</span>
            <select aria-label="Profile" value={status.profile ?? "balanced"} disabled={busy}
              onChange={(e) => act(["driver", "configure", `--profile=${e.target.value}`])}>
              {PROFILES.map((p) => <option key={p}>{p}</option>)}
            </select>
          </label>
          <label className="check">
            <span>Re-check cached data</span>
            <select aria-label="Re-check cached data" value={String(status.settings?.["verify.limit"] ?? "session")} disabled={busy}
              onChange={(e) => act(["driver", "configure", `--set=verify.limit=${e.target.value}`, "--yes"])}>
              {VERIFY.map((v) => <option key={v}>{v}</option>)}
            </select>
          </label>
          {status.limits && (
            <p className="muted">
              Memory cache {status.limits.memory_cache_mb} MB, disk cache {status.limits.disk_cache_gb} GB,{" "}
              {status.limits.workers} workers, {gigabytes((status.limits.inflight_mb ?? 0) * 1024 ** 2)} in flight.
            </p>
          )}
        </>
      )}
      {note}
    </Section>
  );
}
