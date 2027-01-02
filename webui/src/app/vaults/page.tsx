"use client";

import { useEffect, useState } from "react";
import { Page } from "@/components/Page";
import { VaultsPanel } from "@/areas/vault/VaultsPanel";
import { selectProject, storedProject } from "@/lib/recent";

export default function VaultsPage() {
  const [selected, setSelected] = useState<string | null>(null);
  useEffect(() => setSelected(storedProject()?.project_id ?? null), []);

  return (
    <Page title="Vaults" nav="vaults">
      <VaultsPanel
        selectedProjectId={selected}
        onOpen={(project) => {
          selectProject(project);
          // A full load: in the static export a client-side route change can silently fail.
          // eslint-disable-next-line @next/next/no-location-assign-relative-destination
          window.location.assign("/");
        }}
      />
    </Page>
  );
}
