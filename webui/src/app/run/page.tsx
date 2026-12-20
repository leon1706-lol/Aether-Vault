"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { RunsPanel } from "@/components/RunsPanel";
import { EmptyState } from "@/components/States";
import { Page } from "@/components/ui";

// A query-param route (/run?id=<run id>) rather than /run/<id>, so it also works in the static export the desktop app uses.
function RunView() {
  const id = useSearchParams().get("id");
  if (!id) return <EmptyState title="No run selected" hint="Open this page as /run?id=<run id>." />;
  return (
    <Page title="Run" nav="runs">
      <RunsPanel projectId={null} initialRunId={id} />
    </Page>
  );
}

export default function RunPage() {
  return (
    <Suspense fallback={<EmptyState title="Loading…" />}>
      <RunView />
    </Suspense>
  );
}
