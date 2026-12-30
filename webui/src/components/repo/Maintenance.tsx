"use client";

import { useEffect, useState } from "react";
import { DataView, Section } from "@/components/ui";
import { runArgv } from "@/lib/cli";
import { isLite } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { bytes } from "@/components/repo/Diff";
import type { Repo } from "@/components/repo/useRepo";

interface Cleanup {
  objects_removed: number;
  temp_files_removed: number;
  bytes_freed: number;
}

/** Health and integrity checks, storage figures, local cleanup and the folder's settings. */
export function Maintenance({ repo, run }: { repo: string; run: Repo["run"] }) {
  const [report, setReport] = useState<unknown>(null);
  const [preview, setPreview] = useState<Cleanup | null>(null);
  const [fix, setFix] = useState<unknown>(null);
  const show = async (argv: string[]) => {
    const answer = await runArgv(argv, repo);
    setReport(answer.ok ? answer.data : { problem: answer.error, ...(answer.detail as object) });
  };

  return (
    <div className="screen">
      <Section title="Integrity and housekeeping">
        <div className="button-row">
          <button type="button" className="btn btn-ghost" onClick={() => show(["doctor"])}>Health check</button>
          <button type="button" className="btn btn-ghost" onClick={() => show(["fsck"])}>Verify repository</button>
          <button type="button" className="btn btn-ghost" onClick={() => show(["stats"])}>Storage figures</button>
          <button type="button" className="btn btn-ghost"
            onClick={async () => setFix((await runArgv(["doctor", "--fix", "--dry-run"], repo)).data)}>
            Fix what is safe…
          </button>
          <button type="button" className="btn btn-ghost"
            onClick={async () => setPreview((await runArgv(["gc", "--local", "--dry-run"], repo)).data as Cleanup | null)}>
            Clean up…
          </button>
        </div>
        {!!fix && (
          <div aria-label="Proposed repairs">
            <p className="muted">This is what the repair would do. Nothing has changed yet.</p>
            <DataView data={fix} />
            <div className="button-row">
              <button type="button" className="btn btn-primary" onClick={async () => { await run(["doctor", "--fix"]); setFix(null); }}>
                Repair now
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => setFix(null)}>Leave it</button>
            </div>
          </div>
        )}
        {preview && (
          <p>
            Cleaning up would remove {preview.objects_removed} unused object(s) and {preview.temp_files_removed} temporary
            file(s), {bytes(preview.bytes_freed)}.{" "}
            <button type="button" className="btn btn-ghost"
              onClick={async () => {
                await run(["gc", "--local"]);
                setPreview(null);
              }}>
              Clean up now
            </button>
          </p>
        )}
        <DataView data={report} />
      </Section>
      <Settings repo={repo} run={run} />
      <Hold repo={repo} />
    </div>
  );
}

/** `av hold`: while a hold is active, nothing may delete this project's data (AV Main). */
function Hold({ repo }: { repo: string }) {
  const lite = useClientValue(isLite, false);
  const [reason, setReason] = useState("");
  const [shown, setShown] = useState<unknown>(null);
  if (lite) return null;
  const ask = async (verb: "show" | "set" | "release") => {
    const config = (await runArgv(["config"], repo)).data as { project_name?: string } | null;
    const why = verb === "show" ? [] : ["--reason", reason.trim()];
    const answer = await runArgv(["hold", verb, config?.project_name ?? "", ...why], repo);
    setShown(answer.ok ? answer.data : { problem: answer.error });
  };
  return (
    <Section title="Legal hold">
      <p className="muted">
        Data of this project cannot be deleted while a hold is active. Copies on people&apos;s own computers are not reached.
      </p>
      <label className="field">
        <span>Reason</span>
        <input value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <div className="button-row">
        <button type="button" className="btn btn-ghost" onClick={() => void ask("show")}>Show holds</button>
        <button type="button" className="btn btn-ghost" disabled={!reason.trim()} onClick={() => void ask("set")}>Hold</button>
        <button type="button" className="btn btn-ghost" disabled={!reason.trim()} onClick={() => void ask("release")}>
          Release
        </button>
      </div>
      <DataView data={shown} />
    </Section>
  );
}

const FIELDS = [
  ["project_name", "--name", "Project name"],
  ["author", "--author", "Author of commits"],
  ["remote_url", "--remote-url", "Registry address"],
] as const;

/** `av config`: only what was changed is written. */
function Settings({ repo, run }: { repo: string; run: Repo["run"] }) {
  const [saved, setSaved] = useState<Record<string, string>>({});
  const [values, setValues] = useState<Record<string, string>>({});
  const [round, setRound] = useState(0);
  useEffect(() => {
    let current = true;
    runArgv(["config"], repo).then((answer) => {
      if (!current) return;
      const read = Object.fromEntries(
        Object.entries((answer.data as Record<string, unknown> | null) ?? {}).map(([k, v]) => [k, String(v ?? "")])
      );
      setSaved(read);
      setValues(read);
    });
    return () => {
      current = false;
    };
  }, [repo, round]);

  const set = (key: string, value: string) => setValues((old) => ({ ...old, [key]: value }));
  const changed = (key: string) => (values[key] ?? "") !== (saved[key] ?? "");
  const flags = [
    ...FIELDS.filter(([key]) => changed(key) && values[key]).map(([key, flag]) => `${flag}=${values[key]}`),
    ...(changed("compression") ? [`--compression=${values.compression}`] : []),
  ];

  return (
    <Section title="Folder settings">
      {FIELDS.map(([key, , label]) => (
        <label key={key} className="field">
          <span>{label}</span>
          <input value={values[key] ?? ""} onChange={(e) => set(key, e.target.value)} />
        </label>
      ))}
      <label className="field">
        <span>Compress large files in this folder&apos;s store</span>
        <select value={values.compression === "on" ? "on" : "off"} onChange={(e) => set("compression", e.target.value)}>
          <option value="off">Off</option>
          <option value="on">On</option>
        </select>
      </label>
      <div className="button-row">
        <button type="button" className="btn btn-ghost" disabled={!flags.length}
          onClick={async () => (await run(["config", ...flags])).ok && setRound((n) => n + 1)}>
          Save settings
        </button>
      </div>
    </Section>
  );
}
