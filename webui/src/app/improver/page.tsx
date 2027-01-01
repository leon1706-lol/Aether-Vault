"use client";

import { ImproverPanel } from "@/areas/agents/ImproverPanel";
import { Page } from "@/components/Page";

export default function ImproverPage() {
  return (
    <Page title="Improver" nav="improver">
      <ImproverPanel projectId={null} />
    </Page>
  );
}
