"use client";

import { useState } from "react";
import { ask, situation, SITUATION_TEXT, gigabytes, type DriverModule, type DriverStatus, type MountRecord } from "../data";
import { Panel } from "@/ui/Panel";
import { StatusPill } from "@/ui/StatusPill";
import { useAction, useResource } from "@/ui/useResource";

const PROFILES = ["minimal", "balanced", "performance"];
const VERIFY = ["always", "session", "stamp", "tuned"];

/** What of a mount would be interrupted by switching off; empty when nothing would. */
function inUse(m: MountRecord): string {
  const unsent = (m.writeback_status?.local ?? 0) + (m.writeback_status?.unsent_commits ?? 0);
  return [
    m.open_files ? `${m.open_files} open` : "",
    m.mode && m.mode !== "read-only" ? "can hold changes that are not committed" : "",
    unsent ? `${unsent} not sent yet` : "",
  ].filter(Boolean).join(", ");
}

/** The cache that stays when the Driver is off, and removing the Driver: two separate choices. */
function Leftovers({ onChange }: { onChange: () => void }) {
  const cache = useResource(() => ask<{ bytes: number }>(["driver", "cache", "status"]));
  const { busy, run, status } = useAction();
  const bytes = cache.data?.bytes ?? 0;
  return (
    <>
      {bytes > 0 && (
        <p>
          The disk cache of {gigabytes(bytes)} stays.{" "}
          <button type="button" className="btn btn-ghost" disabled={busy}
            onClick={() => run(async () => {
              await ask(["driver", "cache", "clear"]);
              cache.reload();
              return "The disk cache is free again.";
            })}>Also free {gigabytes(bytes)} of disk space</button>
        </p>
      )}
      {/* the desktop bridge asks before it runs this */}
      <button type="button" className="btn btn-ghost" disabled={busy}
        onClick={() => run(async () => { await ask(["driver", "uninstall"]); onChange(); })}>Uninstall</button>
      {status}
    </>
  );
}

/** Which core serves the mounts and how many versions have a saved file list. Reads the cache's records only. */
function Internals({ core }: { core?: DriverStatus["core"] }) {
  const cache = useResource(() => ask<{ mount_indexes?: number }>(["driver", "cache", "status"]));
  const indexes = cache.data?.mount_indexes;
  return (
    <p className="muted">
      {core && <>Core: {core.running} ({core.why}). </>}
      {indexes !== undefined && <>{indexes} saved {indexes === 1 ? "mount index" : "mount indexes"}.</>}
    </p>
  );
}

/** The switch, the modules and the limits. */
export function Power({ status, modules, mounts, onChange }: {
  status: DriverStatus; modules: DriverModule[]; mounts: MountRecord[]; onChange: () => void;
}) {
  const [asking, setAsking] = useState(false);
  const busyMounts = mounts.map((m) => ({ name: m.name || m.path, why: inUse(m) })).filter((m) => m.why);
  const { busy, run, status: note } = useAction();
  const quiet = useResource(() => ask<{ mode: string; active: boolean; reasons: string[] }>(["quiet", "status"]));
  const now = situation(status);
  const act = (argv: string[], done = "") => run(async () => {
    await ask(argv);
    onChange();
    quiet.reload();
    return done;
  });

  return (
    <Panel title="State">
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
            onChange={() => (!status.off && busyMounts.length ? setAsking(true) : act(["driver", status.off ? "on" : "off"]))} />
          <span>AV Driver</span>
        </label>
      )}
      {asking && !status.off && (
        <div role="alert" className="diff-warning">
          <p>Switching off unmounts these. Changes and unsent data stay on disk and are there again when you switch on.</p>
          <ul aria-label="In use">{busyMounts.map((m) => <li key={m.name}>{m.name}: {m.why}</li>)}</ul>
          <div className="button-row">
            <button type="button" className="btn" disabled={busy} onClick={() => { setAsking(false); act(["driver", "off"]); }}>Switch off anyway</button>
            <button type="button" className="btn btn-ghost" onClick={() => setAsking(false)}>Keep it on</button>
          </div>
        </div>
      )}
      {status.off && now !== "missing" && <Leftovers onChange={onChange} />}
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
          <Internals core={status.core} />
        </>
      )}
      {note}
    </Panel>
  );
}
