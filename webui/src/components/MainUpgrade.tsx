"use client";

import { useState } from "react";
import { runArgv } from "@/lib/cli";
import { detectEdition } from "@/lib/edition";
import { useAction } from "@/ui/useResource";

/** The one place AV Lite mentions AV Main. */
export function MainUpgrade() {
  const [open, setOpen] = useState(false);
  const { busy, run, status } = useAction();

  const install = () =>
    run(async () => {
      const answer = await runArgv(["edition", "--set", "main", "--yes"], "");
      if (answer.cancelled) return;
      if (!answer.ok) throw new Error(answer.error ?? "the installation failed");
      await detectEdition();
      // A full load: in the static export a client-side route change can silently fail.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/");
    });

  return (
    <div>
      <button type="button" className="btn btn-ghost" aria-expanded={open} onClick={() => setOpen(!open)}>AV Main</button>
      {open && (
        <div className="card screen-section">
          <p>AV Main adds the registry server and dashboard, research tools, runs, policies and enterprise administration. Your repositories stay exactly as they are.</p>
          <button type="button" className="btn" disabled={busy} onClick={() => window.confirm("Install AV Main with pip now?") && install()}>
            Install AV Main
          </button>
          {status}
        </div>
      )}
    </div>
  );
}
