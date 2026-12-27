"use client";

import { useState } from "react";
import { ask } from "@/lib/driver";
import { Field, Section, useAction } from "@/components/ui";

/** A part that reads its data only when asked, so opening the screen starts nothing extra. */
function useShown<T>(argv: string[]) {
  const [data, setData] = useState<T | null>(null);
  const { busy, run, status } = useAction();
  const read = async () => setData(await ask<T>(argv));
  const show = () => run(read);
  /** Runs a command, says what happened and reads the data again. */
  const act = (command: string[], done: string | ((result: Record<string, unknown>) => string)) =>
    run(async () => {
      const result = await ask<Record<string, unknown>>(command);
      await read();
      return typeof done === "string" ? done : done(result);
    });
  return { data, busy, show, act, status };
}

interface Agent {
  name: string;
  expired: boolean;
}

interface Rule {
  agent: string;
  mount: string;
  allow: boolean;
  mode: string | null;
}

function Agents() {
  const agents = useShown<{ agents: Agent[] }>(["driver", "agent", "list"]);
  const rules = useShown<{ rules: Rule[] }>(["driver", "access", "list"]);
  const [name, setName] = useState("");
  const [rule, setRule] = useState({ agent: "", mount: "", mode: "read-only" });
  const change = (verb: "allow" | "deny") =>
    rules.act(["driver", "access", verb, `--mount=${rule.mount}`, `--mode=${rule.mode}`, rule.agent],
      `${verb === "allow" ? "Allowed" : "Denied"} ${rule.agent} on ${rule.mount}.`);
  const ready = rule.agent && rule.mount;
  return (
    <Section title="Agents and access">
      <button type="button" className="btn" disabled={agents.busy}
        onClick={() => { agents.show(); rules.show(); }}>Show agents and rules</button>
      <ul aria-label="Agents">
        {agents.data?.agents.map((a) => (
          <li key={a.name}>
            {a.name} ({a.expired ? "expired" : "active"}){" "}
            <button type="button" className="btn btn-ghost" disabled={agents.busy}
              onClick={() => agents.act(["driver", "agent", "revoke", a.name], `Revoked ${a.name}.`)}>Revoke {a.name}</button>
          </li>
        ))}
      </ul>
      <Field label="New agent name" value={name} onChange={(e) => setName(e.target.value)} />
      <button type="button" className="btn" disabled={agents.busy || !name}
        onClick={() => agents.act(["driver", "agent", "create", name],
          (made) => `Token for ${name}, shown only now: ${made.token}`)}>Create agent</button>
      {agents.status}
      <ul aria-label="Rules">
        {rules.data?.rules.map((r) => (
          <li key={`${r.agent} ${r.mount} ${r.allow}`}>{r.allow ? "allow" : "deny"} {r.agent} on {r.mount} ({r.mode ?? "every mode"})</li>
        ))}
      </ul>
      <Field label="Agent" value={rule.agent} onChange={(e) => setRule({ ...rule, agent: e.target.value })} />
      <Field label="Mount name, label or path" value={rule.mount} onChange={(e) => setRule({ ...rule, mount: e.target.value })} />
      <label className="field">
        <span>Up to</span>
        <select value={rule.mode} onChange={(e) => setRule({ ...rule, mode: e.target.value })}>
          {["read-only", "overlay", "commit"].map((m) => <option key={m}>{m}</option>)}
        </select>
      </label>
      <div className="button-row">
        <button type="button" className="btn" disabled={rules.busy || !ready} onClick={() => change("allow")}>Allow</button>
        <button type="button" className="btn btn-ghost" disabled={rules.busy || !ready} onClick={() => change("deny")}>Deny</button>
      </div>
      {rules.status}
    </Section>
  );
}

function Models() {
  const models = useShown<{ sessions: { name: string; pid: number }[] }>(["driver", "model", "list"]);
  const [ref, setRef] = useState("");
  return (
    <Section title="Models on the GPU">
      <button type="button" className="btn" disabled={models.busy} onClick={models.show}>Show loaded models</button>
      {models.data?.sessions.length === 0 && <p>No program has a model open.</p>}
      {!!models.data?.sessions.length && <Field label="Version to switch to" value={ref} onChange={(e) => setRef(e.target.value)} />}
      <ul aria-label="Models">
        {models.data?.sessions.map((s) => (
          <li key={s.name}>
            {s.name} (program {s.pid}){" "}
            <button type="button" className="btn" disabled={models.busy || !ref}
              onClick={() => models.act(["driver", "model", "switch", `--ref=${ref}`, s.name], `${s.name} now holds ${ref}.`)}>Switch {s.name}</button>
            <button type="button" className="btn btn-ghost" disabled={models.busy}
              onClick={() => models.act(["driver", "model", "release", s.name], `${s.name}: graphics memory freed.`)}>Free {s.name}</button>
          </li>
        ))}
      </ul>
      {models.status}
    </Section>
  );
}

interface Peers {
  peers: { name: string; address: string | null; revoked: boolean }[];
  shares: Record<string, string>;
  paused: boolean;
}

interface Fabric {
  joined: boolean;
  name?: string;
  role?: string;
  copies?: number;
  paused?: boolean;
  members?: { name: string; address: string; state: string }[];
}

const PAUSED = "Sharing is paused on a public network.";

function Computers() {
  const peers = useShown<Peers>(["driver", "peer", "list"]);
  const fabric = useShown<Fabric>(["driver", "fabric", "status"]);
  const [folder, setFolder] = useState("");
  return (
    <>
      <Section title="Paired computers">
        <button type="button" className="btn" disabled={peers.busy} onClick={peers.show}>Show paired computers</button>
        {peers.data?.paused && <p>{PAUSED}</p>}
        <ul aria-label="Computers">
          {peers.data?.peers.map((p) => (
            <li key={p.name}>
              {p.name} {p.address ?? "(asks only)"}{" "}
              {p.revoked ? "revoked" : (
                <button type="button" className="btn btn-ghost" disabled={peers.busy}
                  onClick={() => peers.act(["driver", "peer", "revoke", p.name], `${p.name} can no longer ask.`)}>Revoke {p.name}</button>
              )}
            </li>
          ))}
        </ul>
        <ul aria-label="Shared repositories">
          {Object.entries(peers.data?.shares ?? {}).map(([project, root]) => (
            <li key={project}>
              {root}{" "}
              <button type="button" className="btn btn-ghost" disabled={peers.busy}
                onClick={() => peers.act(["driver", "peer", "unshare", project], `Stopped sharing ${root}.`)}>Stop sharing {root}</button>
            </li>
          ))}
        </ul>
        <Field label="Folder to share with paired computers" value={folder} onChange={(e) => setFolder(e.target.value)} />
        <button type="button" className="btn" disabled={peers.busy || !folder}
          onClick={() => peers.act(["driver", "peer", "share", folder], `Sharing ${folder}.`)}>Share</button>
        {peers.status}
      </Section>
      <Section title="Fabric">
        <button type="button" className="btn" disabled={fabric.busy} onClick={fabric.show}>Show the group</button>
        {fabric.data && !fabric.data.joined && <p>This computer is in no group.</p>}
        {fabric.data?.joined && (
          <>
            <p>{fabric.data.name} ({fabric.data.role}), {fabric.data.copies} copies of each object.</p>
            {fabric.data.paused && <p>{PAUSED}</p>}
            <ul aria-label="Members">
              {fabric.data.members?.map((m) => (
                <li key={m.name}>
                  {m.name} {m.address} {m.state}{" "}
                  {fabric.data?.role === "owner" && m.name !== fabric.data.name && (
                    <button type="button" className="btn btn-ghost" disabled={fabric.busy}
                      onClick={() => fabric.act(["driver", "fabric", "revoke", m.name], `${m.name} is out.`)}>Remove {m.name}</button>
                  )}
                </li>
              ))}
            </ul>
            <button type="button" className="btn btn-ghost" disabled={fabric.busy}
              onClick={() => fabric.act(["driver", "fabric", "leave"], "Left the group.")}>Leave the group</button>
          </>
        )}
        {fabric.status}
      </Section>
    </>
  );
}

interface Repair {
  on: boolean;
  last_pass: number | null;
  report: { checked: number; repaired: unknown[]; lost: { object: string; repository: string }[] } | null;
}

function SelfRepair() {
  const repair = useShown<Repair>(["driver", "repair", "status"]);
  const report = repair.data?.report;
  return (
    <Section title="Self-repair">
      <button type="button" className="btn" disabled={repair.busy} onClick={repair.show}>Show results</button>
      {repair.data && (
        <>
          <p>
            {repair.data.on ? "On: checks while the PC is idle." : "Off."}{" "}
            {repair.data.last_pass ? `Last pass ${new Date(repair.data.last_pass * 1000).toLocaleString()}.` : "No pass yet."}{" "}
            {report && `${report.checked} checked, ${report.repaired.length} repaired, ${report.lost.length} lost.`}
          </p>
          <ul aria-label="Lost objects">
            {report?.lost.map((l) => <li key={l.object}>{l.object.slice(0, 12)} in {l.repository}</li>)}
          </ul>
          <div className="button-row">
            <button type="button" className="btn" disabled={repair.busy}
              onClick={() => repair.act(["driver", "repair", "run"], "Checked.")}>Check now</button>
            <button type="button" className="btn btn-ghost" disabled={repair.busy}
              onClick={() => repair.act(["driver", "repair", repair.data?.on ? "off" : "on"], "Saved.")}>
              {repair.data.on ? "Turn self-repair off" : "Turn self-repair on"}
            </button>
          </div>
        </>
      )}
      {repair.status}
    </Section>
  );
}

function Jobs() {
  const [form, setForm] = useState({ repo: "", ref: "main", file: "" });
  const { busy, run, status } = useAction();
  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: e.target.value });
  return (
    <Section title="Sealed jobs">
      <Field label="Repository of the job" value={form.repo} onChange={set("repo")} />
      <Field label="Version to seal" value={form.ref} onChange={set("ref")} />
      <Field label="Job file" value={form.file} onChange={set("file")} />
      <div className="button-row">
        <button type="button" className="btn" disabled={busy || !form.repo || !form.ref || !form.file}
          onClick={() => run(async () => {
            const made = await ask<{ files: number; commit: string }>(
              ["driver", "job", "seal", `--repo=${form.repo}`, `--ref=${form.ref}`, `--out=${form.file}`]);
            return `Sealed ${made.commit.slice(0, 12)}: ${made.files} files.`;
          })}>Seal</button>
        <button type="button" className="btn btn-ghost" disabled={busy || !form.file}
          onClick={() => run(async () => {
            const found = await ask<{ job: string }>(["driver", "job", "verify", form.file]);
            return `Job ${found.job} is in order.`;
          })}>Check the job file</button>
        <button type="button" className="btn btn-ghost" disabled={busy || !form.file}
          onClick={() => run(async () => {
            const freed = await ask<{ job: string }>(["driver", "job", "release", form.file]);
            return `Released job ${freed.job}.`;
          })}>Release</button>
      </div>
      {status}
    </Section>
  );
}

/** Agents, models, other computers, self-repair and sealed jobs. */
export function Panels() {
  return (
    <>
      <Agents />
      <Models />
      <Computers />
      <SelfRepair />
      <Jobs />
    </>
  );
}
