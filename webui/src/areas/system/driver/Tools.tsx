"use client";

import { useState } from "react";
import Link from "next/link";
import { ask, gigabytes } from "../data";
import { Panel } from "@/ui/Panel";
import { useAction } from "@/ui/useResource";

interface Check {
  name: string;
  ok: boolean;
  detail: string;
  fix?: string;
}

interface Hardware {
  cpu?: { name?: string; physical?: number; logical?: number };
  ram_gb?: number;
  gpu?: { name?: string; vram_gb?: number } | null;
}

interface CacheStatus {
  objects: number;
  bytes: number;
  budget: number;
  quarantined: number;
  verify: string;
}

// Read-only views of the rest; each runs only when asked for.
const VIEWS: [string, string[]][] = [
  ["Workloads", ["driver", "workload", "list"]],
  ["Kernel module", ["driver", "kernel", "status"]],
  ["Log", ["driver", "logs"]],
];

const LEARN: [string, string][] = [
  ["Show learned loading", "status"], ["Learn", "on"], ["Stop learning", "off"], ["Forget what was learned", "clear"],
];

/** Cache, hardware, health and the views of the less used parts. */
export function Tools() {
  const [cache, setCache] = useState<CacheStatus | null>(null);
  const [hardware, setHardware] = useState<Hardware | null>(null);
  const [checks, setChecks] = useState<Check[] | null>(null);
  const [view, setView] = useState<{ title: string; text: string } | null>(null);
  const { busy, run, status } = useAction();
  const load = <T,>(argv: string[], into: (data: T) => void) => run(async () => into(await ask<T>(argv)));

  return (
    <>
      <Panel title="Cache">
        <div className="button-row">
          <button type="button" className="btn" disabled={busy} onClick={() => load(["driver", "cache", "status"], setCache)}>Show cache use</button>
          <button type="button" className="btn" disabled={busy}
            onClick={() => load(["driver", "cache", "clear"], () => setCache(null))}>Clear the cache</button>
        </div>
        {cache && (
          <p>
            {cache.objects} objects, {gigabytes(cache.bytes)} of {gigabytes(cache.budget)}; {cache.quarantined} set aside as damaged;
            re-checked: {cache.verify}.
          </p>
        )}
      </Panel>
      <Panel title="Hardware">
        <div className="button-row">
          <button type="button" className="btn" disabled={busy} onClick={() => load(["driver", "hardware"], setHardware)}>Show hardware</button>
          <button type="button" className="btn" disabled={busy}
            onClick={() => load<unknown>(["driver", "hardware", "--tune", "--show-choices"], (data) => setView({ title: "Tuning", text: JSON.stringify(data, null, 2) }))}>
            Tune for this PC
          </button>
        </div>
        {hardware && (
          <p>
            {hardware.cpu?.name} ({hardware.cpu?.physical} cores), {hardware.ram_gb} GB memory,{" "}
            {hardware.gpu?.name ? `${hardware.gpu.name}, ${hardware.gpu.vram_gb} GB` : "no supported graphics card"}.
          </p>
        )}
      </Panel>
      <Panel title="Health">
        <button type="button" className="btn" disabled={busy}
          onClick={() => load<{ checks: Check[] }>(["driver", "doctor"], (d) => setChecks(d.checks))}>Run the doctor</button>
        <ul aria-label="Checks">
          {checks?.map((c) => (
            <li key={c.name}>{c.ok ? "✓" : "✗"} {c.name}: {c.detail}{!c.ok && c.fix ? ` — ${c.fix}` : ""}</li>
          ))}
        </ul>
      </Panel>
      <Panel title="Learned loading">
        <p>Remembers what a training run reads and in which order, and fetches it ahead the next time. It stays on this PC.</p>
        <div className="button-row">
          {LEARN.map(([title, action]) => (
            <button key={title} type="button" className="btn btn-ghost" disabled={busy}
              onClick={() => load<unknown>(["driver", "learn", action], (data) => setView({ title: "Learned loading", text: JSON.stringify(data, null, 2) }))}>
              {title}
            </button>
          ))}
        </div>
      </Panel>
      <Panel title="More">
        <div className="button-row">
          {VIEWS.map(([title, argv]) => (
            <button key={title} type="button" className="btn btn-ghost" disabled={busy}
              onClick={() => load<unknown>(argv, (data) => setView({ title, text: JSON.stringify(data, null, 2) }))}>
              {title}
            </button>
          ))}
        </div>
        {view && <pre className="output" aria-label={view.title}>{view.text}</pre>}
        <p><Link href="/commands?group=Operations">Every Driver command</Link>: running sealed jobs, pairing, joining a fabric, data folders, containers.</p>
        {status}
      </Panel>
    </>
  );
}
