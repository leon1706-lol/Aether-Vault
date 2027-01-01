import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import DashboardPage from "../page";

const dashboard = vi.hoisted(() => ({ calls: [] as (string | null)[], refresh: vi.fn() }));

vi.mock("@/areas/vault/useDashboard", () => ({
  useDashboard: (_ms: number, projectId: string | null) => {
    dashboard.calls.push(projectId);
    return { data: { health: null, refs: {}, commits: [], stats: null, error: null }, loading: false, refresh: dashboard.refresh };
  },
}));

const stub = (name: string) => function Stub(props: Record<string, unknown>) {
  return (
  <div data-testid={name}>
    {name}
    {typeof props.projectId === "string" ? `:project=${props.projectId}` : ""}
    {typeof props.initialRunId === "string" ? `:run=${props.initialRunId}` : ""}
    {typeof props.initialSlotAHash === "string" ? `:a=${props.initialSlotAHash}` : ""}
    {typeof props.initialPath === "string" ? `:path=${props.initialPath}` : ""}
    {typeof props.onOpen === "function" && (
      <button onClick={() => (props.onOpen as (p: unknown) => void)({ project_id: "pid", project_name: "My Project", commit_count: 1, last_push: null })}>open-project</button>
    )}
    {typeof props.onCompareWeights === "function" && (
      <button onClick={() => (props.onCompareWeights as (a: string, b: string) => void)("hashA", "hashB")}>compare</button>
    )}
  </div>
);
};

vi.mock("@/components/Sidebar", () => ({
  SIDEBAR_STORAGE_KEY: "av.sidebar",
  sidebarState: () => ({ compact: false, closed: [] }),
  Sidebar: ({ onSelect }: { onSelect: (id: string) => void }) => (
    <nav>
      {["dashboard", "commits", "branches", "metrics", "storage", "weight-diff", "projects", "runs", "improver", "regression", "bogus"].map((id) => (
        <button key={id} onClick={() => onSelect(id)}>{`tab-${id}`}</button>
      ))}
    </nav>
  ),
}));
vi.mock("@/components/TopBar", () => ({
  TopBar: ({ title, projectName, onClearProject, onRefresh }: { title: string; projectName: string | null; onClearProject: () => void; onRefresh: () => void }) => (
    <header>
      <span data-testid="title">{title}</span>
      <span data-testid="project">{projectName ?? "none"}</span>
      <button onClick={onClearProject}>clear-project</button>
      <button onClick={onRefresh}>refresh</button>
    </header>
  ),
}));
// Each screen's area; the page is mocked screen by screen.
const SCREENS = {
  OverviewPanel: "vault",
  VaultsPanel: "vault",
  ModelsPanel: "models",
  LineagePanel: "research",
  WeightDiffPanel: "vault",
  RunsPanel: "runs",
  CommitsPanel: "vault",
  BranchesPanel: "vault",
  MetricsScreen: "runs",
  StoragePanel: "vault",
  ImproverPanel: "agents",
  RegressionPanel: "evaluation",
};
for (const [name, area] of Object.entries(SCREENS)) {
  vi.doMock(`@/areas/${area}/${name}`, () => ({ [name]: stub(name) }));
}

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
  dashboard.calls.length = 0;
  dashboard.refresh.mockClear();
});

async function load() {
  vi.resetModules();
  const mod = await import("../page");
  return render(<mod.default />);
}

describe("DashboardPage", () => {
  it("starts on the dashboard tab and switches tabs, syncing the URL", async () => {
    const user = userEvent.setup();
    await load();
    expect(await screen.findByTestId("OverviewPanel")).toBeInTheDocument();
    expect(screen.getByTestId("title")).toHaveTextContent("Overview");
    const tabs: Record<string, string> = {
      commits: "CommitsPanel", branches: "BranchesPanel", metrics: "MetricsScreen", storage: "StoragePanel",
      "weight-diff": "WeightDiffPanel", projects: "VaultsPanel", runs: "RunsPanel", improver: "ImproverPanel", regression: "RegressionPanel",
    };
    for (const [tab, panel] of Object.entries(tabs)) {
      await user.click(screen.getByRole("button", { name: `tab-${tab}` }));
      expect(await screen.findByTestId(panel)).toBeInTheDocument();
      expect(window.location.search).toContain(`tab=${tab}`);
    }
    await user.click(screen.getByRole("button", { name: "tab-bogus" }));
    expect(screen.getByTestId("title")).toHaveTextContent("bogus");
    expect(document.querySelector(".page-content")?.children.length).toBe(0);
    await user.click(screen.getByRole("button", { name: "refresh" }));
    expect(dashboard.refresh).toHaveBeenCalled();
  });

  it("lands on the tab, run and weight-diff selection named in the URL", async () => {
    window.history.replaceState(null, "", "/?tab=runs&run=r1&a=ha&b=hb&path=m.safetensors");
    await load();
    expect(await screen.findByText(/RunsPanel.*run=r1/)).toBeInTheDocument();
    window.history.replaceState(null, "", "/?tab=nope");
    await load();
    expect((await screen.findAllByTestId("OverviewPanel")).length).toBeGreaterThan(0);
  });

  it("drops run and weight-diff params when leaving their tabs", async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, "", "/?tab=weight-diff&a=ha&b=hb&path=p&run=r1");
    await load();
    expect(await screen.findByText(/WeightDiffPanel.*a=ha.*path=p/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "tab-commits" }));
    expect(window.location.search).not.toContain("a=ha");
    expect(window.location.search).not.toContain("path=");
    expect(window.location.search).not.toContain("run=");
  });

  it("opens a project, persists it, scopes the dashboard and clears it", async () => {
    const user = userEvent.setup();
    await load();
    await user.click(screen.getByRole("button", { name: "tab-projects" }));
    await user.click(await screen.findByRole("button", { name: "open-project" }));
    await waitFor(() => expect(screen.getByTestId("project")).toHaveTextContent("My Project"));
    expect(JSON.parse(window.localStorage.getItem("aether-vault:selected-project") as string).project_id).toBe("pid");
    expect(dashboard.calls.at(-1)).toBe("pid");
    expect(screen.getByTestId("title")).toHaveTextContent("Overview");
    await user.click(screen.getByRole("button", { name: "clear-project" }));
    expect(screen.getByTestId("project")).toHaveTextContent("none");
    expect(window.localStorage.getItem("aether-vault:selected-project")).toBeNull();
  });

  it("restores a saved project and discards a corrupt one", async () => {
    window.localStorage.setItem("aether-vault:selected-project", JSON.stringify({ project_id: "saved", project_name: "Saved", commit_count: 0, last_push: null }));
    await load();
    await waitFor(() => expect(screen.getByTestId("project")).toHaveTextContent("Saved"));
    window.localStorage.setItem("aether-vault:selected-project", "{broken");
    await load();
    await waitFor(() => expect(window.localStorage.getItem("aether-vault:selected-project")).toBeNull());
  });

  it("jumps from a run to the weight diff with both slots filled", async () => {
    const user = userEvent.setup();
    await load();
    await user.click(screen.getByRole("button", { name: "tab-runs" }));
    await user.click(await screen.findByRole("button", { name: "compare" }));
    expect(await screen.findByText(/WeightDiffPanel.*a=hashA/)).toBeInTheDocument();
    expect(window.location.search).toContain("tab=weight-diff");
  });
});

describe("DashboardPage in the desktop app", () => {
  it("sends the first launch to the connect screen instead of an empty dashboard", () => {
    window.localStorage.clear();
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    const replace = vi.fn();
    const real = window.location;
    Object.defineProperty(window, "location", { configurable: true, value: { ...real, replace, search: "" } });
    try {
      render(<DashboardPage />);
      expect(replace).toHaveBeenCalledWith("/connect");
    } finally {
      Object.defineProperty(window, "location", { configurable: true, value: real });
      delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    }
  });
});
