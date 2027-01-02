"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { isDesktop } from "@/lib/config";
import { rememberRepo } from "@/lib/recent";
import { onDrop, pickFile, pickFolder } from "@/lib/tauri";
import { useClientValue } from "@/hooks/useClientValue";
import { av, move, size, type Found, type Moved, type Plan, type Project, type Report, type Sides, type Views,
  type Why } from "./migrate";
import { DataTable } from "@/ui/DataTable";
import { DataView } from "@/ui/DataView";
import { Field, Panel } from "@/ui/Panel";
import { Page } from "@/components/Page";
import { StatusPill } from "@/ui/StatusPill";
import { SubNav } from "@/ui/SubNav";
import { useAction } from "@/ui/useResource";
import { EmptyState } from "@/ui/States";

const VIEWS = [["move", "This computer"], ["moved", "Moved here"], ["bridges", "Keep your tools"],
  ["certificate", "Certificate"], ["organisation", "Organisation"]] as const;
type View = (typeof VIEWS)[number][0];
const SECRET_CHOICES = [["exclude", "Leave those files out"], ["redact", "Blank the secrets"],
  ["import", "Import them as they are"]] as const;
const BRIDGES = [["git-lfs", "Git LFS"], ["dvc", "DVC"]] as const;

type Action = ReturnType<typeof useAction>;

const PLAN_TABS = [["summary", "Summary"], ["structure", "Structure"], ["dependencies", "Dependencies"],
  ["conflicts", "Conflicts"], ["privacy", "Privacy"]] as const;
const ENCRYPTED = { true: "encrypted", false: "not encrypted", null: "stays on this computer" };

function PlanView({ plan, into, views }: { plan: Plan; into: string; views?: Views }) {
  const [tab, setTab] = useState<(typeof PLAN_TABS)[number][0]>("summary");
  const [low, high] = plan.estimate?.seconds ?? [0, 0];
  return (
    <Panel title={`Plan: ${plan.source.platform}`}>
      <SubNav label="Plan" views={PLAN_TABS} value={tab} onChange={setTab} />
      {tab === "summary" && (
        <>
          <p>
            {plan.revisions} revisions, {plan.files} files, {size(plan.bytes)} to copy into <code>{into}</code>, about {low} to{" "}
            {high} seconds. The source is only read.
          </p>
          {plan.refs.length > 0 && <p>Branches and tags: {plan.refs.join(", ")}</p>}
          {plan.advice && (
            <>
              <p>Recommended: {plan.advice.mode}, because {plan.advice.why}.</p>
              <p>Needs {plan.advice.needs.join("; ")}. Downtime {plan.advice.downtime}.</p>
              <ul aria-label="How sure">
                {plan.advice.confidence.map((c) => <li key={c.what}>{c.what}: {c.confidence} ({c.why})</li>)}
              </ul>
              {plan.advice.not_taken.length > 0 && <p>Not taken over: {plan.advice.not_taken.join(", ")}</p>}
            </>
          )}
          {plan.warnings.length > 0 && (
            <ul aria-label="Warnings">{plan.warnings.map((w, i) => <li key={i}>{w.message} {w.item ?? ""}</li>)}</ul>
          )}
        </>
      )}
      {tab === "structure" && Object.entries(views?.tree ?? {}).map(([ref, names]) => (
        <div key={ref}>
          <h3>{ref}</h3>
          <ul aria-label={`Folders of ${ref}`}>
            {Object.entries(names).map(([name, count]) => <li key={name}>{name}{name.endsWith("/") ? ` (${count} files)` : ""}</li>)}
          </ul>
        </div>
      ))}
      {tab === "dependencies" && (
        <>
          {views?.dependencies && (
            <ul aria-label="What the project holds and needs">
              {views.dependencies.nodes.slice(1, 201).map((n) => <li key={n.id}>{n.kind}: {n.name}</li>)}
            </ul>
          )}
          <pre aria-label="History graph" tabIndex={0}>{views?.graph}</pre>
          {views?.impact.length ? (
            <ul aria-label="Files that name the old tool">
              {views.impact.map((f) => <li key={f.file}>{f.file}: line {f.lines.join(", ")}</li>)}
            </ul>
          ) : <p>No file here names the old tool.</p>}
        </>
      )}
      {tab === "conflicts" && (
        views?.conflicts.length || plan.left_out.length ? (
          <ul aria-label="Conflicts">
            {(views?.conflicts ?? plan.left_out.map((l) => ({ kind: "left out", name: l.path, reason: l.reason })))
              .map((c) => <li key={`${c.kind}:${c.name}`}>{c.name}: {c.reason}</li>)}
          </ul>
        ) : <p>No conflicts.</p>
      )}
      {tab === "privacy" && (
        <>
          <ul aria-label="Where the data goes">
            {(plan.data_path ?? []).map((s) => <li key={s.step}>{s.step}: {s.where} ({ENCRYPTED[`${s.encrypted}`]})</li>)}
          </ul>
          <p>Every file is searched for passwords and keys before it is committed. A find stops the move and asks you what to do.</p>
        </>
      )}
    </Panel>
  );
}

/** Health by part, the source beside the result, and why any one file is as it is. */
function Review({ report, into, action }: { report: Report; into: string; action: Action }) {
  const [path, setPath] = useState("");
  const [why, setWhy] = useState<{ path: string; history: Why[] } | null>(null);
  const [sides, setSides] = useState<Sides | null>(null);
  const ask = <T,>(argv: string[], show: (data: T) => void) =>
    void action.run(async () => show(await av<T>(["migrate", "report", report.id, "--into", into, ...argv])));
  return (
    <>
      {report.health?.parts && (
        <ul aria-label="Health by part">
          {Object.entries(report.health.parts).map(([name, value]) => <li key={name}>{name}: {value} of 100</li>)}
        </ul>
      )}
      <Field label="Why is a file as it is?" value={path} onChange={(e) => setPath(e.target.value)} />
      <div className="button-row">
        <button type="button" className="btn" disabled={action.busy || !path.trim()}
          onClick={() => ask(["--explain", path.trim()], setWhy)}>
          Why?
        </button>
        <button type="button" className="btn" disabled={action.busy} onClick={() => ask(["--compare"], setSides)}>
          Side by side
        </button>
      </div>
      {why && (
        <ul aria-label={`History of ${why.path}`}>
          {why.history.map((h) => (
            <li key={h.revision}>{h.revision.slice(0, 12)}: {h.state}, {h.reason}{h.verified ? ", checked" : ", not checked"}</li>
          ))}
        </ul>
      )}
      {sides && (
        <>
          <table aria-label="Source and result">
            <thead><tr><th scope="col">What</th><th scope="col">Source</th><th scope="col">Result</th></tr></thead>
            <tbody>
              {(["files", "revisions", "refs", "bytes"] as const).map((name) => (
                <tr key={name}><th scope="row">{name}</th><td>{sides[name].source}</td><td>{sides[name].result}</td></tr>
              ))}
            </tbody>
          </table>
          {Object.entries(sides.renamed).map(([name, ref]) => <p key={name}>{name} is now {ref}</p>)}
          {sides.not_copied.length > 0 && <p>Not copied: {sides.not_copied.slice(0, 50).join(", ")}</p>}
        </>
      )}
    </>
  );
}

function Outcome({ report, into, action, onReport }: {
  report: Report; into: string; action: Action; onReport: (next: Report | null) => void;
}) {
  const [shown, setShown] = useState<unknown>(null);
  const router = useRouter();
  const done = report.state === "finalised";
  const run = (work: () => Promise<string | void>) => void action.run(work);
  return (
    <Panel title={done ? "Moved" : "Not finished"}>
      <p>
        <StatusPill tone={done ? "ok" : "warn"}>{report.state}</StatusPill> {report.commits} commits, {size(report.bytes)}
        {report.health && `, health ${report.health.score} of 100`}
      </p>
      <ul aria-label="Files by result">
        {Object.entries(report.counts).filter(([, n]) => n).map(([name, n]) => <li key={name}>{n} {name.replaceAll("_", " ")}</li>)}
      </ul>
      {report.open.length > 0 && (
        <ul aria-label="Open points">{report.open.slice(0, 50).map((o) => <li key={o.path}>{o.path}: {o.reason}</li>)}</ul>
      )}
      <Review report={report} into={into} action={action} />
      {!done && report.secrets.length > 0 && (
        <div role="group" aria-label="Secrets found">
          <p className="diff-warning">These files hold what looks like a password or key. Nothing was moved.</p>
          <ul>{report.secrets.slice(0, 40).map((s) => <li key={`${s.path}:${s.line}`}>{s.path} line {s.line}: {s.kind}</li>)}</ul>
          <div className="button-row">
            {SECRET_CHOICES.map(([choice, label]) => (
              <button key={choice} type="button" className="btn" disabled={action.busy}
                onClick={() => run(async () => {
                  onReport((await move(["migrate", "resume", report.id, "--into", into, "--on-secret", choice])).report);
                })}>
                {label}
              </button>
            ))}
          </div>
        </div>
      )}
      {!done && (
        <div className="button-row">
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => run(async () => {
              onReport((await move(["migrate", "resume", report.id, "--into", into])).report);
            })}>
            Continue
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => run(async () => {
              await av(["migrate", "cancel", report.id, "--into", into]);
              onReport(null);
              return "Cancelled. What it had added is removed.";
            })}>
            Cancel
          </button>
        </div>
      )}
      {done && (
        <div className="button-row">
          <button type="button" className="btn"
            onClick={() => {
              rememberRepo(into);
              router.push("/repo");
            }}>
            Open project
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => run(async () => setShown(await av(["migrate", "suggest", report.id, "--into", into])))}>
            Show setup changes
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => run(async () => {
              await av(["migrate", "suggest", report.id, "--into", into, "--apply", "--yes"]);
              return "Changed in one commit; `av revert` undoes it.";
            })}>
            Make the changes
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => run(async () => setShown(await av(["migrate", "certificate", "show", report.id], into)))}>
            Certificate
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => run(async () => {
              await av(["migrate", "rollback", report.id, "--into", into, "--yes"]);
              onReport(null);
              return "Taken back.";
            })}>
            Undo
          </button>
        </div>
      )}
      <DataView data={shown} />
    </Panel>
  );
}

/** Asks `migrate status` every two seconds: what is done, how fast, what failed and when it should end. */
function Running({ root, since }: { root: string; since: number }) {
  const [row, setRow] = useState<{ moved: Moved; seconds: number } | null>(null);
  useEffect(() => {
    const timer = setInterval(() => {
      av<{ migrations: Moved[] }>(["migrate", "status", "--into", root]).then((found) => {
        const moved = found.migrations.find((m) => m.state === "running");
        if (moved) setRow({ moved, seconds: (Date.now() - since) / 1000 });
      }, () => undefined);  // not there yet: the run sets the repository up first
    }, 2000);
    return () => clearInterval(timer);
  }, [root, since]);
  if (!row) return null;
  const { done = 0, revisions = 0, failed = 0, retries = 0 } = row.moved;
  const rate = done / row.seconds;
  return (
    <p role="status" aria-label="Progress">
      {done} of {revisions} revisions, {rate.toFixed(1)} per second
      {rate > 0 && `, about ${Math.ceil((revisions - done) / rate)} seconds left`}
      {retries > 0 && `, ${retries} requests tried again`}
      {failed > 0 && `, ${failed} files failed`}
    </p>
  );
}

interface Login {
  name: string;
  title: string;
  added: boolean;
  already: boolean;
}

/** Sign-ins other tools keep on this PC; the secret stays where it is. */
function SignIns({ action }: { action: Action }) {
  const [logins, setLogins] = useState<Login[] | null>(null);
  const load = async () => setLogins((await av<{ logins: Login[] }>(["connection", "import", "--list"])).logins);
  return (
    <Panel title="Sign in">
      <p className="muted">Needed only for a private source. Use a sign-in that another tool already keeps on this computer.</p>
      <div className="button-row">
        <button type="button" className="btn" disabled={action.busy} onClick={() => void action.run(load)}>Show sign-ins</button>
      </div>
      {logins && (logins.length ? (
        <ul aria-label="Sign-ins">
          {logins.map((l) => (
            <li key={l.name}>
              {l.title}{" "}
              {l.added || l.already ? <StatusPill tone="ok">in use</StatusPill> : (
                <button type="button" className="btn" disabled={action.busy}
                  onClick={() => void action.run(async () => {
                    await av(["connection", "import", "--use-login", l.name]);
                    await load();
                  })}>
                  Use {l.name}
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : <EmptyState title="No sign-in of a supported tool found" />)}
    </Panel>
  );
}

function Move() {
  const [location, setLocation] = useState("");
  const [into, setInto] = useState("");
  const [found, setFound] = useState<Found[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [plan, setPlan] = useState<{ plan: Plan; into: string; views?: Views } | null>(null);
  const [running, setRunning] = useState<{ since: number; root: string } | null>(null);
  const [report, setReport] = useState<Report | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const action = useAction();
  useEffect(() => onDrop(setLocation), []);
  const target = () => (into.trim() ? ["--into", into.trim()] : []);
  const clear = () => {
    setPlan(null);
    setReport(null);
    setProjects([]);
  };

  const look = () => action.run(async () => {
    clear();
    setPlan(await av(["migrate", "guided", location.trim(), "--dry-run", "--views", ...target()]));
  });
  const start = () => action.run(async () => {
    setRunning({ since: Date.now(), root: (plan as { into: string }).into });
    try {
      const result = await move(["migrate", "guided", location.trim(), "--yes", ...target()]);
      setReport(result.report);
    } finally {
      setRunning(null);
    }
  });
  const pause = async () => {
    const root = report ? into : (plan as { into: string }).into;
    const rows = (await av<{ migrations: Moved[] }>(["migrate", "status", "--into", root])).migrations;
    const running = rows.find((m) => m.state === "running");
    if (running) await av(["migrate", "pause", running.id, "--into", root]);
  };

  return (
    <>
      <Panel title="Bring a project to Aether-Vault.">
        <p className="muted">Your source is not changed. Nothing is finished until every file is checked.</p>
        <Field label="Folder or address" value={location} onChange={(e) => setLocation(e.target.value)} />
        <p className="muted">
          <button type="button" className="btn" onClick={() => void action.run(async () => setLocation((await pickFolder()) ?? location))}>
            Choose folder…
          </button>{" "}
          or drop one onto the window.
        </p>
        <Field label="Into (optional)" value={into} onChange={(e) => setInto(e.target.value)} />
        <div className="button-row">
          <button type="button" className="btn" disabled={action.busy || !location.trim()} onClick={() => void look()}>
            Look
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => void action.run(async () => {
              setChosen([]);
              setFound((await av<{ found: Found[] }>(["migrate", "scan", ...(location.trim() ? [location.trim()] : [])])).found);
            })}>
            Find on this computer
          </button>
        </div>
      </Panel>
      <SignIns action={action} />
      {found && (found.length ? (
        <Panel title="Found">
          <ul aria-label="Found on this computer">
            {found.map((f) => (
              <li key={f.path}>
                <label>
                  <input type="checkbox" checked={chosen.includes(f.path)}
                    onChange={(e) => setChosen(e.target.checked ? [...chosen, f.path] : chosen.filter((p) => p !== f.path))} />{" "}
                  {f.source}, {size(f.bytes)}{f.in_av ? ", already in AV" : ""}: <code>{f.path}</code>
                </label>
              </li>
            ))}
          </ul>
          <button type="button" className="btn" disabled={action.busy || !chosen.length}
            onClick={() => {
              if (chosen.length === 1) {
                setLocation(chosen[0]);
                setFound(null);
                return;
              }
              void action.run(async () => {
                clear();
                setProjects((await move(["migrate", ...chosen, "--yes"])).projects);
              });
            }}>
            {chosen.length > 1 ? `Move ${chosen.length} projects` : "Use this one"}
          </button>
        </Panel>
      ) : <EmptyState title="Nothing found" hint="Name a folder of your own and look again." />)}
      {plan && !report && (
        <>
          <PlanView plan={plan.plan} into={plan.into} views={plan.views} />
          <div className="button-row">
            <button type="button" className="btn" disabled={action.busy} onClick={() => void start()}>Start</button>
            {action.busy && <button type="button" className="btn" onClick={() => void pause()}>Pause</button>}
          </div>
          {running && <Running root={running.root} since={running.since} />}
        </>
      )}
      {report && <Outcome report={report} into={into.trim() || (plan as { into: string }).into} action={action} onReport={setReport} />}
      {projects.length > 0 && (
        <ul aria-label="Projects">
          {projects.map((p) => <li key={p.location}>{p.state}: <code>{p.location}</code> {p.error ?? ""}</li>)}
        </ul>
      )}
      {action.busy && <p role="status">Working…</p>}
      {action.status}
    </>
  );
}

function MovedHere() {
  const [folder, setFolder] = useState("");
  const [rows, setRows] = useState<Moved[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [shown, setShown] = useState<unknown>(null);
  const action = useAction();
  const load = async () => {
    setRows((await av<{ migrations: Moved[] }>(["migrate", "status", "--into", folder.trim()])).migrations);
  };
  const act = (argv: string[], said = "") => void action.run(async () => {
    setShown(await av([...argv, "--into", folder.trim()]));
    await load();
    return said;
  });
  return (
    <>
      <Field label="Project folder" value={folder} onChange={(e) => setFolder(e.target.value)} />
      <button type="button" className="btn" disabled={action.busy || !folder.trim()}
        onClick={() => void action.run(async () => {
          setShown(null);
          setSelected(null);
          await load();
        })}>
        Show
      </button>
      {rows && (rows.length ? (
        <DataTable label="Migrations" rows={rows} rowKey={(m) => m.id} selected={selected} onSelect={(m) => setSelected(m.id)}
          columns={[
            { key: "id", label: "Id", value: (m) => m.id },
            { key: "state", label: "State", value: (m) => m.state },
            { key: "platform", label: "From", value: (m) => m.source.platform },
            { key: "location", label: "Where", value: (m) => m.source.location },
          ]} />
      ) : <EmptyState title="Nothing was migrated into this folder" />)}
      {selected && (
        <div className="button-row">
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => act(["migrate", "report", selected, "--format", "json"])}>Report</button>
          <button type="button" className="btn" disabled={action.busy} onClick={() => act(["migrate", "sync", selected], "Up to date.")}>
            Fetch what is new
          </button>
          <button type="button" className="btn" disabled={action.busy} onClick={() => act(["migrate", "verify", selected], "Checked.")}>
            Check again
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => act(["migrate", "rollback", selected, "--yes"], "Taken back.")}>Undo</button>
        </div>
      )}
      <DataView data={shown} />
      {action.status}
    </>
  );
}

function Bridges() {
  const [folder, setFolder] = useState("");
  const [state, setState] = useState<Record<string, { active: boolean; repo: string }> | null>(null);
  const action = useAction();
  const load = async () => setState(await av(["bridge", "status"], folder.trim()));
  const [mlflow, setMlflow] = useState<unknown>(null);
  return (
    <Panel title="Keep using your old tools">
      <p className="muted">Git LFS, DVC and MLflow go on working as before and store their files in Aether-Vault.</p>
      <Field label="Project folder" value={folder} onChange={(e) => setFolder(e.target.value)} />
      <button type="button" className="btn" disabled={action.busy || !folder.trim()} onClick={() => void action.run(load)}>Show</button>
      {state && (
        <ul aria-label="Bridges">
          {BRIDGES.map(([tool, label]) => (
            <li key={tool}>
              {label} <StatusPill tone={state[tool]?.active ? "ok" : "info"}>{state[tool]?.active ? "on" : "off"}</StatusPill>{" "}
              <button type="button" className="btn" disabled={action.busy}
                onClick={() => void action.run(async () => {
                  const on = state[tool]?.active;
                  await av(on ? ["bridge", "remove", tool] : ["bridge", "setup", tool, "--yes"], folder.trim());
                  await load();
                })}>
                {state[tool]?.active ? `Switch ${label} off` : `Switch ${label} on`}
              </button>
            </li>
          ))}
        </ul>
      )}
      <button type="button" className="btn" disabled={action.busy || !folder.trim()}
        onClick={() => void action.run(async () => setMlflow(await av(["bridge", "setup", "mlflow", "--yes"], folder.trim())))}>
        Show the MLflow address
      </button>
      <DataView data={mlflow} />
      {action.status}
    </Panel>
  );
}

function Certificate() {
  const [file, setFile] = useState("");
  const [target, setTarget] = useState("");
  const [shown, setShown] = useState<unknown>(null);
  const action = useAction();
  useEffect(() => onDrop(setFile), []);
  return (
    <Panel title="Check a certificate">
      <p className="muted">
        It records what was compared and what was found, and is signed by the person or organisation named in it. It is not a
        certification by an independent authority.
      </p>
      <Field label="Certificate file" value={file} onChange={(e) => setFile(e.target.value)} />
      <p className="muted">
        <button type="button" className="btn" onClick={() => void action.run(async () => setFile((await pickFile()) ?? file))}>
          Choose file…
        </button>{" "}
        or drop one onto the window.
      </p>
      <Field label="Save a copy to (optional)" value={target} onChange={(e) => setTarget(e.target.value)} />
      <div className="button-row">
        <button type="button" className="btn" disabled={action.busy || !file.trim()}
          onClick={() => void action.run(async () => {
            setShown(await av(["migrate", "certificate", "verify", file.trim()]));
            return "Unchanged and signed.";
          })}>
          Check
        </button>
        <button type="button" className="btn" disabled={action.busy || !file.trim() || !target.trim()}
          onClick={() => void action.run(async () => {
            await av(["migrate", "certificate", "export", file.trim(), target.trim()]);
            return "Saved.";
          })}>
          Save
        </button>
        <button type="button" className="btn" disabled={action.busy || !file.trim() || !target.trim()}
          onClick={() => void action.run(async () => {
            await av(["migrate", "certificate", "export", file.trim(), target.trim(), "--hide-names"]);
            return "Saved with names hidden.";
          })}>
          Save with names hidden
        </button>
      </div>
      <DataView data={shown} />
      {action.status}
    </Panel>
  );
}

interface Job {
  id: string;
  state: string;
  source: string;
  target_project: string;
  owner: string;
  plan_hash: string;
}

interface Kept {
  id: string;
  result: string;
  project: string;
  signer: string;
}

function Organisation() {
  const [folder, setFolder] = useState("");
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [shown, setShown] = useState<unknown>(null);
  const [kept, setKept] = useState<Kept[] | null>(null);
  const [rules, setRules] = useState("");
  const [planFile, setPlanFile] = useState("");
  const action = useAction();
  const ask = <T,>(argv: string[]) => av<T>(["migrate", "org", ...argv], folder.trim());
  const load = async () => setJobs((await ask<{ jobs: Job[] }>(["job", "list"])).jobs);
  const job = jobs?.find((j) => j.id === selected);
  const act = (argv: string[]) => void action.run(async () => {
    setShown(await ask(argv));
    await load();
  });
  return (
    <Panel title="Organisation">
      <p className="muted">Jobs on the registry. Needs AV Main and a folder linked to the registry.</p>
      <Field label="Project folder" value={folder} onChange={(e) => setFolder(e.target.value)} />
      <div className="button-row">
        <button type="button" className="btn" disabled={action.busy || !folder.trim()}
          onClick={() => void action.run(async () => {
            setShown(null);
            await load();
          })}>
          Show jobs
        </button>
        <button type="button" className="btn" disabled={action.busy || !folder.trim()} onClick={() => act(["batch", "list"])}>
          Batches
        </button>
        <button type="button" className="btn" disabled={action.busy || !folder.trim()} onClick={() => act(["dry-run"])}>
          Dry run
        </button>
        <button type="button" className="btn" disabled={action.busy || !folder.trim()} onClick={() => act(["summary"])}>
          Summary
        </button>
        <button type="button" className="btn" disabled={action.busy || !folder.trim()}
          onClick={() => void action.run(async () => setKept((await ask<{ certificates: Kept[] }>(["certificates"])).certificates))}>
          All certificates
        </button>
        <button type="button" className="btn" disabled={action.busy || !folder.trim()} onClick={() => void action.run(async () => {
          setShown(await ask(["connection", "list"]));
        })}>
          Connections and regions
        </button>
      </div>
      <Field label="New rules file" value={rules} onChange={(e) => setRules(e.target.value)} />
      <Field label="Plan file to try them on" value={planFile} onChange={(e) => setPlanFile(e.target.value)} />
      <button type="button" className="btn" disabled={action.busy || !rules.trim() || !planFile.trim()}
        onClick={() => void action.run(async () => {
          setShown(await av(["policy", "company", "test", rules.trim(), "--plan", planFile.trim()], folder.trim()));
        })}>
        Test the rules
      </button>
      {kept && (kept.length ? (
        <DataTable label="Certificates" rows={kept} rowKey={(c) => c.id} onSelect={(c) => act(["certificates", c.id])}
          columns={[
            { key: "project", label: "Project", value: (c) => c.project },
            { key: "result", label: "Result", value: (c) => c.result },
            { key: "signer", label: "Signed by", value: (c) => c.signer },
          ]} />
      ) : <EmptyState title="No certificates" />)}
      {jobs && (jobs.length ? (
        <DataTable label="Jobs" rows={jobs} rowKey={(j) => j.id} selected={selected} onSelect={(j) => setSelected(j.id)}
          columns={[
            { key: "source", label: "Source", value: (j) => j.source },
            { key: "target", label: "Into", value: (j) => j.target_project },
            { key: "owner", label: "Owner", value: (j) => j.owner },
            { key: "state", label: "State", value: (j) => j.state },
          ]} />
      ) : <EmptyState title="No jobs" />)}
      {job && (
        <div className="button-row">
          <button type="button" className="btn" disabled={action.busy} onClick={() => act(["job", "show", job.id])}>Plan and history</button>
          <button type="button" className="btn" disabled={action.busy} onClick={() => act(["permissions", "show", job.id])}>
            Suggested rights
          </button>
          <button type="button" className="btn" disabled={action.busy}
            onClick={() => act(["permissions", "apply", job.id, "--yes"])}>
            Grant them
          </button>
          {job.state === "awaiting_approval" && (
            <>
              <button type="button" className="btn" disabled={action.busy}
                onClick={() => act(["approve", job.id, "--plan-hash", job.plan_hash])}>Approve</button>
              <button type="button" className="btn" disabled={action.busy} onClick={() => act(["reject", job.id])}>Reject</button>
            </>
          )}
          {job.state === "failed" && (
            <button type="button" className="btn" disabled={action.busy} onClick={() => act(["retry", job.id])}>Run again</button>
          )}
        </div>
      )}
      <DataView data={shown} />
      {action.status}
    </Panel>
  );
}

const SCREENS: Record<View, () => React.JSX.Element> = {
  move: Move, moved: MovedHere, bridges: Bridges, certificate: Certificate, organisation: Organisation,
};

export default function MigratePage() {
  const desktop = useClientValue<boolean | null>(isDesktop, null);
  const [view, setView] = useState<View>("move");
  const Screen = SCREENS[view];
  return (
    <Page title="Migrate" nav="migrate" description="Bring projects and their history from other tools.">
      {desktop === null && <EmptyState title="Loading…" />}
      {desktop === false && <EmptyState title="Migrating a folder needs the desktop app or `av migrate`." />}
      {desktop && (
        <>
          <SubNav label="Migration" views={VIEWS} value={view} onChange={setView} />
          <Screen />
        </>
      )}
    </Page>
  );
}
