"use client";

import { ImproverPanel } from "@/components/ImproverPanel";
import { Page } from "@/components/ui";

export default function ImproverPage() {
  return (
    <Page title="Improver" nav="improver">
      <ImproverPanel projectId={null} />
    </Page>
  );
}
