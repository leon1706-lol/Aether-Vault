"use client";

import { useState } from "react";
import { DataView, Section } from "@/components/ui";
import { runArgv } from "@/lib/cli";
import { bytes } from "@/components/repo/Diff";
import type { Repo } from "@/components/repo/useRepo";

interface Cleanup {
  objects_removed: number;
  temp_files_removed: number;
  bytes_freed: number;
}

/** Integrity check, storage figures and local cleanup (always previewed first). */
export function Maintenance({ repo, run }: { repo: string; run: Repo["run"] }) {
  const [report, setReport] = useState<unknown>(null);
  const [preview, setPreview] = useState<Cleanup | null>(null);
  const show = async (argv: string[]) => {
    const answer = await runArgv(argv, repo);
    setReport(answer.ok ? answer.data : { problem: answer.error, ...(answer.detail as object) });
  };

  return (
    <Section title="Integrity and housekeeping">
      <div className="button-row">
        <button type="button" className="btn btn-ghost" onClick={() => show(["fsck"])}>Verify repository</button>
        <button type="button" className="btn btn-ghost" onClick={() => show(["stats"])}>Storage figures</button>
        <button type="button" className="btn btn-ghost"
          onClick={async () => setPreview((await runArgv(["gc", "--local", "--dry-run"], repo)).data as Cleanup | null)}>
          Clean up…
        </button>
      </div>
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
      <p className="muted">
        In a terminal only: <code>av stash</code>, <code>av reflog</code>, <code>av reset</code>, <code>av revert</code>,{" "}
        <code>av config</code>.
      </p>
    </Section>
  );
}
