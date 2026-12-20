"use client";

// The AV Main actions of the registry screens. Each one runs in the open local folder through `LocalActions`.
import { useState } from "react";
import { LocalActions } from "@/components/LocalActions";
import type { Repo } from "@/components/repo/useRepo";

const metricFlags = (text: string) =>
  text.split(/[\s,]+/).filter((entry) => entry.includes("=")).map((entry) => `--metric=${entry}`);

/** Promote a version into a branch: the policy's verdict first, then the decision. */
export function PromoteActions({ hash, projectId }: { hash: string; projectId?: string | null }) {
  const [branch, setBranch] = useState("main");
  const [checked, setChecked] = useState("");
  const key = `${hash}:${branch.trim()}`;
  return (
    <LocalActions title="Promote this version" projectId={projectId}>
      {(run, busy) => (
        <div className="button-row">
          <input aria-label="Branch to promote into" value={branch} onChange={(e) => setBranch(e.target.value)} />
          <button type="button" className="btn" disabled={busy || !branch.trim()}
            onClick={async () => {
              const answer = await run(["promote", hash, `--into=${branch.trim()}`, "--dry-run"]);
              // A dry run succeeds for a refusal too; only the decision says which it was.
              setChecked((answer.data as { decision?: string } | null)?.decision === "allow" ? key : "");
            }}>
            Check policy
          </button>
          <button type="button" className="btn btn-primary" disabled={busy || checked !== key}
            onClick={() => run(["promote", hash, `--into=${branch.trim()}`])}>
            Promote
          </button>
        </div>
      )}
    </LocalActions>
  );
}

/** Start a run in the open folder, and finish the one that is running there. */
export function RunControls({ projectId, onDone }: { projectId?: string | null; onDone: () => void }) {
  const [name, setName] = useState("");
  const [metrics, setMetrics] = useState("");
  return (
    <LocalActions title="Start or finish a run" projectId={projectId} onDone={onDone}>
      {(run, busy) => (
        <>
          <div className="button-row">
            <input aria-label="Run name" placeholder="Run name (optional)" value={name} onChange={(e) => setName(e.target.value)} />
            <button type="button" className="btn" disabled={busy}
              onClick={async () => (await run(["run", "start", ...(name.trim() ? ["--", name.trim()] : [])])).ok && setName("")}>
              Start run
            </button>
          </div>
          <div className="button-row">
            <input aria-label="Final metrics" placeholder="Final metrics, e.g. val_loss=0.21 acc=0.93" value={metrics}
              onChange={(e) => setMetrics(e.target.value)} />
            <button type="button" className="btn" disabled={busy} onClick={() => run(["run", "finish", ...metricFlags(metrics)])}>
              Finish run
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy}
              onClick={() => run(["run", "finish", "--fail", ...metricFlags(metrics)])}>
              Finish as failed
            </button>
          </div>
        </>
      )}
    </LocalActions>
  );
}

interface Note {
  note: string;
  ts?: string;
}

/** Stop a run from outside, and read or leave context notes for whoever works on it next. */
export function RunActions({ runId, projectId }: { runId: string; projectId?: string | null }) {
  const [reason, setReason] = useState("");
  return (
    <LocalActions title="Act on this run" projectId={projectId}>
      {(run, busy) => (
        <>
          <div className="button-row">
            <input aria-label="Reason to stop" placeholder="Reason, e.g. plateau (optional)" value={reason}
              onChange={(e) => setReason(e.target.value)} />
            <button type="button" className="btn" disabled={busy}
              onClick={() => run(["run", "stop", ...(reason.trim() ? [`--reason=${reason.trim()}`] : []), "--", runId])}>
              Stop this run
            </button>
          </div>
          <ContextNotes run={run} busy={busy} />
        </>
      )}
    </LocalActions>
  );
}

function ContextNotes({ run, busy }: { run: Repo["run"]; busy: boolean }) {
  const [note, setNote] = useState("");
  const [notes, setNotes] = useState<Note[] | null>(null);
  const read = async () => {
    const answer = await run(["context", "show"]);
    if (answer.ok) setNotes((answer.data as { notes?: Note[] } | null)?.notes ?? []);
  };
  return (
    <>
      <div className="button-row">
        <input aria-label="Context note" placeholder="Note for the next person or agent" value={note}
          onChange={(e) => setNote(e.target.value)} />
        <button type="button" className="btn" disabled={busy || !note.trim()}
          onClick={async () => (await run(["context", "note", "--", note.trim()])).ok && setNote("")}>
          Add note
        </button>
        <button type="button" className="btn btn-ghost" disabled={busy} onClick={read}>Read notes</button>
      </div>
      {notes && (
        <ul aria-label="Context notes">
          {!notes.length && <li className="muted">No notes yet.</li>}
          {notes.map((n, i) => (
            <li key={`${n.ts}-${i}`}>{n.note} <small className="muted">{n.ts?.slice(0, 16).replace("T", " ")}</small></li>
          ))}
        </ul>
      )}
    </>
  );
}

/** Run a canary, and freeze or unfreeze promotions and self-edits. */
export function SafetyActions({ projectId, onDone }: { projectId?: string | null; onDone: () => void }) {
  const [name, setName] = useState("");
  const [reason, setReason] = useState("");
  return (
    <LocalActions title="Canaries and freeze" projectId={projectId} onDone={onDone}>
      {(run, busy) => (
        <>
          <div className="button-row">
            <input aria-label="Canary name" placeholder="Canary name" value={name} onChange={(e) => setName(e.target.value)} />
            <button type="button" className="btn" disabled={busy || !name.trim()} onClick={() => run(["canary", "run", "--", name.trim()])}>
              Run canary
            </button>
          </div>
          <div className="button-row">
            <input aria-label="Freeze reason" placeholder="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} />
            <button type="button" className="btn" disabled={busy}
              onClick={() => run(["freeze", "on", ...(reason.trim() ? [`--reason=${reason.trim()}`] : [])])}>
              Freeze promotions
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => run(["freeze", "off"])}>Unfreeze</button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => run(["freeze", "status"])}>Freeze status</button>
          </div>
        </>
      )}
    </LocalActions>
  );
}

/** Compare the chosen runs side by side with `av compare runs`. */
export function CompareRunsActions({ runIds, projectId }: { runIds: string[]; projectId?: string | null }) {
  return (
    <LocalActions title="Compare runs" projectId={projectId}>
      {(run, busy) => (
        <div className="button-row">
          <button type="button" className="btn" disabled={busy || runIds.length < 2}
            onClick={() => run(["compare", "runs", "--", ...runIds])}>
            Compare {runIds.length} selected
          </button>
          <span className="muted">Tick two or more runs.</span>
        </div>
      )}
    </LocalActions>
  );
}

/** Storage figures and the integrity check of the open folder. */
export function FolderStorage({ projectId }: { projectId?: string | null }) {
  return (
    <LocalActions title="This folder's storage" projectId={projectId}>
      {(run, busy) => (
        <div className="button-row">
          <button type="button" className="btn" disabled={busy} onClick={() => run(["stats"])}>Storage figures</button>
          <button type="button" className="btn" disabled={busy} onClick={() => run(["fsck"])}>Verify repository</button>
        </div>
      )}
    </LocalActions>
  );
}
