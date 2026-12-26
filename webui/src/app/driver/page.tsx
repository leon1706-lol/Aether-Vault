"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { isDesktop } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { invoke } from "@/lib/tauri";
import { ask, type DriverModule, type DriverStatus, type MountRecord } from "@/lib/driver";
import { Page, useLoad } from "@/components/ui";
import { EmptyState, ErrorState } from "@/components/States";
import { Power } from "@/components/driver/Power";
import { Mounts, type Start } from "@/components/driver/Mounts";
import { Tools } from "@/components/driver/Tools";
import { Panels } from "@/components/driver/Panels";

const EVERY = 5000;

async function load() {
  const status = await ask<DriverStatus>(["driver", "status"]);
  const installed = status.phase !== "not_installed";
  const modules = installed ? (await ask<{ modules: DriverModule[] }>(["driver", "modules"])).modules : [];
  // Listing mounts is asked of a running runtime only, so looking never starts one.
  const mounts = status.running ? (await ask<{ mounts: MountRecord[] }>(["fs", "mounts"])).mounts : [];
  return { status, modules, mounts };
}

/** Reads the small state file through the app, never by starting `av`, and only while the screen is visible. */
function useStateChanges(onChange: () => void) {
  useEffect(() => {
    let last: string | null = null;
    const timer = window.setInterval(async () => {
      if (document.visibilityState !== "visible") return;
      const now = await invoke<string>("driver_state").catch(() => null);
      if (now !== null && last !== null && now !== last) onChange();
      last = now ?? last;
    }, EVERY);
    return () => window.clearInterval(timer);
  }, [onChange]);
}

function Driver({ start }: { start: Start }) {
  const state = useLoad(load);
  useStateChanges(state.reload);

  if (state.error) return <ErrorState message={state.error} onRetry={state.reload} />;
  if (!state.data) return <EmptyState title="Loading…" />;
  const { status, modules, mounts } = state.data;
  return (
    <>
      <Power status={status} modules={modules} mounts={mounts} onChange={state.reload} />
      {status.phase === "active" && !status.off && (
        <>
          <Mounts mounts={mounts} start={start} onChange={state.reload} />
          <Panels />
          <Tools />
        </>
      )}
    </>
  );
}

function Screen() {
  const params = useSearchParams();
  const desktop = useClientValue(isDesktop, false);
  const [start] = useState<Start>(() => ({
    repo: params.get("repo") ?? undefined, ref: params.get("ref") ?? undefined, diff: params.get("diff") ?? undefined,
  }));
  return (
    <Page title="AV Driver" nav="driver" description="Open a version of your data as an ordinary folder.">
      {desktop ? <Driver start={start} /> : <EmptyState title="The Driver screen needs the desktop app" />}
    </Page>
  );
}

export default function DriverPage() {
  return (
    <Suspense fallback={<EmptyState title="Loading…" />}>
      <Screen />
    </Suspense>
  );
}
