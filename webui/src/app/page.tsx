"use client";

import { useEffect, useState } from "react";
import { useDashboard } from "@/areas/vault/useDashboard";
import { useClientValue } from "@/hooks/useClientValue";
import { AppShell } from "@/components/AppShell";
import { OverviewPanel } from "@/areas/vault/OverviewPanel";
import { VaultsPanel } from "@/areas/vault/VaultsPanel";
import { ModelsPanel } from "@/areas/models/ModelsPanel";
import { LineagePanel } from "@/areas/research/LineagePanel";
import { WeightDiffPanel } from "@/areas/vault/WeightDiffPanel";
import { RunsPanel } from "@/areas/runs/RunsPanel";
import { CommitsPanel } from "@/areas/vault/CommitsPanel";
import { BranchesPanel } from "@/areas/vault/BranchesPanel";
import { MetricsScreen } from "@/areas/runs/MetricsScreen";
import { StoragePanel } from "@/areas/vault/StoragePanel";
import { ImproverPanel } from "@/areas/agents/ImproverPanel";
import { RegressionPanel } from "@/areas/evaluation/RegressionPanel";
import type { Project } from "@/areas/vault/data";
import { isLite, needsConnect } from "@/lib/config";
import { TAB_TITLES } from "@/lib/navigation";
import { selectProject, storedProject } from "@/lib/recent";

export default function DashboardPage() {
  const [active, setActive] = useState("dashboard");
  // The run id to deep-link into (?run=<id>) — read once on mount and handed down;
  // RunsPanel owns updating this param itself as the user navigates within the tab.
  const [initialRunId, setInitialRunId] = useState<string | null>(null);
  // v1.3.0 (todo.md item 25): same deep-link pattern for the weight-diff tab
  // (?tab=weight-diff&a=<hash>&b=<hash>&path=<relPath>) — read once on mount, handed
  // down; WeightDiffPanel owns updating these params itself as slots/path change.
  const [initialWeightDiff, setInitialWeightDiff] = useState<{
    a: string | null; b: string | null; path: string | null;
  }>({ a: null, b: null, path: null });
  // null = no project selected, dashboard shows every project on the shared registry
  // (preserves the original pre-Projects-tab behavior). Persisted across reloads.
  const [selectedProject, setSelectedProject] = useState<Project | null>(null);
  const lite = useClientValue(isLite, false);

  useEffect(() => {
    if (needsConnect()) {
      window.location.replace("/connect");
      return;
    }
    setSelectedProject(storedProject());
    // Deep linking: ?tab=<id>&run=<id> in the URL — read once after mount (not a lazy
    // useState initializer, to avoid an SSR/client hydration mismatch) so a
    // shared/reloaded link lands on the right tab/run.
    const params = new URLSearchParams(window.location.search);
    const tab = params.get("tab");
    if (tab && tab in TAB_TITLES) setActive(tab);
    setInitialRunId(params.get("run"));
    setInitialWeightDiff({ a: params.get("a"), b: params.get("b"), path: params.get("path") });
  }, []);

  function selectTab(tab: string) {
    setActive(tab);
    const params = new URLSearchParams(window.location.search);
    params.set("tab", tab);
    if (tab !== "runs") params.delete("run"); // leaving the tab drops the deep link
    if (tab !== "weight-diff") {
      params.delete("a");
      params.delete("b");
      params.delete("path");
    }
    window.history.replaceState(null, "", `?${params.toString()}`);
  }

  const { data, loading, refresh } = useDashboard(15000, selectedProject?.project_id ?? null);

  function openProject(project: Project) {
    setSelectedProject(project);
    selectProject(project);
    selectTab("dashboard");
  }

  function clearProject() {
    setSelectedProject(null);
    selectProject(null);
  }

  // v1.3.0 (todo.md item 25): cross-link from a run's linked commits into the weight-diff
  // tab, both slots pre-filled — RunsPanel calls this with (olderHash, newerHash).
  function openWeightDiff(a: string, b: string, path: string | null = null) {
    setInitialWeightDiff({ a, b, path });
    selectTab("weight-diff");
  }

  const projectId = selectedProject?.project_id ?? null;

  return (
    <AppShell
      active={active === "projects" ? "vaults" : active}
      title={TAB_TITLES[active] ?? active}
      onSelectTab={selectTab}
      health={data?.health ?? null}
      loading={loading}
      onRefresh={refresh}
      project={selectedProject}
      onClearProject={clearProject}
    >
      {active === "weight-diff" ? (
        <WeightDiffPanel
          projectId={projectId}
          initialSlotAHash={initialWeightDiff.a}
          initialSlotBHash={initialWeightDiff.b}
          initialPath={initialWeightDiff.path}
        />
      ) : active === "projects" ? (
        <VaultsPanel selectedProjectId={projectId} onOpen={openProject} />
      ) : active === "models" ? (
        <ModelsPanel projectId={projectId} onCompareWeights={openWeightDiff} />
      ) : active === "lineage" ? (
        <LineagePanel projectId={projectId} />
      ) : active === "runs" ? (
        <RunsPanel projectId={projectId} initialRunId={initialRunId} onCompareWeights={openWeightDiff} />
      ) : active === "improver" ? (
        <ImproverPanel projectId={projectId} />
      ) : active === "regression" ? (
        <RegressionPanel projectId={projectId} />
      ) : active === "commits" ? (
        <CommitsPanel refs={data?.refs ?? {}} projectId={projectId} />
      ) : active === "branches" ? (
        <BranchesPanel
          refs={data?.refs ?? {}}
          commits={data?.commits ?? []}
          loading={loading}
          projectId={projectId}
          error={data?.error ?? null}
        />
      ) : active === "metrics" ? (
        <MetricsScreen
          commits={data?.commits ?? []}
          refs={data?.refs ?? {}}
          loading={loading}
          error={data?.error ?? null}
          projectId={projectId}
        />
      ) : active === "storage" ? (
        <StoragePanel stats={data?.stats ?? null} commits={data?.commits ?? []} loading={loading} projectId={projectId} />
      ) : active === "dashboard" ? (
        <OverviewPanel data={data} loading={loading} projectId={projectId} lite={lite} />
      ) : null}
    </AppShell>
  );
}
