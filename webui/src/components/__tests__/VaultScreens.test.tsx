import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LineagePanel } from "@/areas/research/LineagePanel";
import { ModelsPanel } from "@/areas/models/ModelsPanel";
import { MetricsScreen, BENCHMARK_DOCS } from "@/areas/runs/MetricsScreen";
import { OverviewPanel } from "@/areas/vault/OverviewPanel";
import { VaultsPanel } from "@/areas/vault/VaultsPanel";
import VaultsPage from "@/app/vaults/page";
import { vaultFacts } from "@/areas/vault/useVaultRows";
import { checkpointRows, models, runOf } from "@/areas/vault/checkpoints";
import type { Commit } from "@/areas/vault/data";
import { rememberRepo, selectProject, storedProject } from "@/lib/recent";
import { browser, envelope, registry } from "./helpers";
import { fakeAv, openVault } from "./fakeAv";

const layer = { name: "w", hash: "h", size: 4 };
const commit = (hash: string, day: number, model: string, extra: Partial<Commit> = {}): Commit => ({
  hash, message: `message ${hash}`, author: "ann", timestamp: `2026-12-${day}T10:00:00`, parent_hash: null,
  root_tree_hash: null, tags: [], metrics: {}, project_id: "p1", project_name: "vision",
  tree: { "m.safetensors": { hash: model, size: 2048, type: "file", layers: [layer] }, "a.txt": { hash: "t", size: 1, type: "file", layers: [] } },
  ...extra,
});
const first = commit("c1aaaaaaaa", 10, "v1");
const same = commit("c2aaaaaaaa", 11, "v1", { parent_hash: first.hash });
const third = commit("c3aaaaaaaa", 12, "v2", { parent_hash: same.hash, tags: ["run:r1"], parents: [same.hash] });
const commits = [third, same, first];

const project = { project_id: "p1", project_name: "vision", commit_count: 1, last_push: "2026-12-12T10:00:00" };
const other = { project_id: "p2", project_name: "tabular", commit_count: 2, last_push: null };
const run = (id: string, extra = {}) => ({
  id, project_id: "p1", name: null, status: "completed", parent_run_id: null, created_by: null, metrics_summary: {},
  created_at: null, completed_at: null, ...extra,
});

const status = (extra = {}) => envelope({ branch: "main", staged: [], modified: [], deleted: [], removed: [], untracked: [], queued: 0, ...extra });

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState(null, "", "/");
});
afterEach(() => {
  browser();
  vi.unstubAllGlobals();
});

describe("checkpoints", () => {
  it("numbers rows by age and lists a model once per change", () => {
    expect(checkpointRows(commits).map((r) => [r.iteration, r.commitHash])).toEqual([[1, first.hash], [2, same.hash], [3, third.hash]]);
    const [model] = models([...commits, { ...first, hash: "x", tree: undefined, timestamp: null, project_id: undefined }]);
    expect(model.versions.map((v) => v.commit.hash)).toEqual([third.hash, first.hash]);
    expect(runOf(third)).toBe("r1");
    expect(runOf(first)).toBeNull();
    const elsewhere = { ...first, project_id: undefined, project_name: undefined };
    expect(models([elsewhere, third]).map((m) => m.project)).toEqual(["vision", null]);
  });
});

describe("vault facts", () => {
  it("tells a missing folder, a plain folder and a failure apart", async () => {
    fakeAv({ status: { error: "av_not_found" } });
    expect((await vaultFacts("x")).state).toBe("missing-folder");
    fakeAv({ status: { code: 10, stdout: "", stderr: "" } as never });
    expect((await vaultFacts("x")).state).toBe("no-repository");
    fakeAv({ status: envelope(null, false, { code: "validation", message: "bad" }) });
    expect(await vaultFacts("x")).toEqual({ state: "error", problem: "validation: bad" });
    fakeAv({ status: status({ staged: ["a"], untracked: ["b"], queued: 2 }), log: envelope(null, false), config: envelope(null, false) });
    expect(await vaultFacts("x")).toMatchObject({ state: "ok", pending: 2, queued: 2, last: null, projectId: null });
  });
});

describe("vaults", () => {
  const folders = ["C:/w/vision", "C:/w/clean", "C:/w/gone"];
  const table = {
    status: (_: string[], cwd: string) =>
      cwd.endsWith("gone") ? { error: "av_not_found" } : status(cwd.endsWith("vision") ? { modified: ["m"], queued: 1 } : {}),
    log: (_: string[], cwd: string) => envelope({ commits: cwd.endsWith("vision") ? [{ short: "abc", message: "last", timestamp: "" }] : [] }),
    config: (_: string[], cwd: string) => envelope({ project_id: cwd.endsWith("vision") ? "p1" : "none" }),
  };

  it("lists folders and projects with their state, filters and searches", async () => {
    folders.forEach(rememberRepo);
    fakeAv(table);
    registry({ "GET /api/projects": { projects: [project, other] } });
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, href: "http://localhost/vaults", search: "" });
    const open = vi.fn();
    render(<VaultsPanel selectedProjectId="p1" onOpen={open} />);
    const vision = await screen.findByRole("article", { name: "vision", description: "" }).catch(() => null);
    expect(vision).toBeDefined();
    const local = screen.getByRole("region", { name: "Local vaults" });
    expect(await within(local).findByText("1 pending")).toBeInTheDocument();
    expect(within(local).getByText("1 queued")).toBeInTheDocument();
    expect(within(local).getByText("Clean")).toBeInTheDocument();
    expect(within(local).getByText("Folder not found")).toBeInTheDocument();
    expect(await within(local).findByText("Linked to vision")).toBeInTheDocument();
    expect(within(local).getByText("abc last")).toBeInTheDocument();
    expect(within(local).getByText("no versions yet")).toBeInTheDocument();

    const registryList = screen.getByRole("region", { name: "Registry projects" });
    expect(within(registryList).getByText("Selected")).toBeInTheDocument();
    expect(within(registryList).getByText("last push never")).toBeInTheDocument();
    expect(within(registryList).getByText("1 version")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open tabular" }));
    expect(open).toHaveBeenCalledWith(other);

    await userEvent.click(screen.getByRole("tab", { name: "Local vaults" }));
    expect(screen.queryByRole("region", { name: "Registry projects" })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Registry projects" }));
    expect(screen.queryByRole("region", { name: "Local vaults" })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "All" }));
    await userEvent.type(screen.getByLabelText("Search vaults"), "zzz");
    expect(screen.getAllByText("Nothing matches.")).toHaveLength(2);
    await userEvent.clear(screen.getByLabelText("Search vaults"));

    await userEvent.click(screen.getByRole("button", { name: "Remove gone from the list" }));
    expect(screen.queryByText("Folder not found")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Open clean" }));
    expect(assign).toHaveBeenCalledWith("/repo");
    expect(window.localStorage.getItem("av.repo")).toBe("C:/w/clean");
  });

  it("creates, opens and clones a vault", async () => {
    let picked: string | null = null;
    const ran = fakeAv(
      { ...table, init: envelope({}), clone: envelope({}) },
      { "plugin:dialog|open": () => picked }
    );
    registry({ "GET /api/projects": { projects: [other] } });
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, href: "http://localhost/vaults", search: "" });
    render(<VaultsPanel selectedProjectId={null} onOpen={vi.fn()} />);
    expect(screen.getByText("No folder yet. Create a vault or open one.")).toBeInTheDocument();
    const clone = await screen.findByRole("button", { name: "Get a local copy of tabular" });
    await userEvent.click(clone);
    await userEvent.click(screen.getByRole("button", { name: "New vault" }));
    await userEvent.click(screen.getByRole("button", { name: "Open folder" }));
    expect(ran).toEqual([]);
    expect(assign).not.toHaveBeenCalled();

    picked = "C:\\new\\";
    await userEvent.click(clone);
    await waitFor(() => expect(window.localStorage.getItem("av.repo")).toBe("C:\\new\\tabular"));
    expect(ran).toContain("clone --remote-url=http://localhost:8000 -- tabular tabular");
    picked = "/srv/data";
    await userEvent.click(clone);
    await waitFor(() => expect(window.localStorage.getItem("av.repo")).toBe("/srv/data/tabular"));
    await userEvent.click(screen.getByRole("button", { name: "New vault" }));
    await waitFor(() => expect(ran).toContain("init --mode=local --yes --no-repl"));
    await userEvent.click(screen.getByRole("button", { name: "Open folder" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/repo"));
  });

  it("says why a vault could not be made, and when av or the registry is missing", async () => {
    rememberRepo("C:/w/vision");
    fakeAv(
      { edition: { error: "av_not_found" }, init: envelope(null, false, { code: "validation", message: "exists" }) },
      { "plugin:dialog|open": "C:/x" }
    );
    registry({ "GET /api/projects": [500, {}] });
    render(<VaultsPanel selectedProjectId={null} onOpen={vi.fn()} />);
    expect(await screen.findByText("av is not installed")).toBeInTheDocument();
    expect(await screen.findByText(/Failed to load projects/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New vault" }));
    expect(await screen.findByText(/validation: exists/)).toBeInTheDocument();
  });

  it("shows only the registry in a browser, and only folders in AV Lite", async () => {
    registry({ "GET /api/projects": { projects: [] } });
    const view = render(<VaultsPanel selectedProjectId={null} onOpen={vi.fn()} />);
    expect(await screen.findByText("No projects have pushed to this registry yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New vault" })).toBeNull();
    view.unmount();
    fakeAv(table);
    window.localStorage.setItem("av.edition", "lite");
    const fetchMock = registry({});
    render(<VaultsPanel selectedProjectId={null} onOpen={vi.fn()} />);
    expect(screen.queryByRole("region", { name: "Registry projects" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "All" })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("is a screen of its own that opens a project on the overview", async () => {
    selectProject(project);
    registry({ "GET /api/projects": { projects: [other] } });
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, href: "http://localhost/vaults", search: "" });
    render(<VaultsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Open tabular" }));
    expect(assign).toHaveBeenCalledWith("/");
    expect(storedProject()?.project_id).toBe("p2");
  });
});

describe("models and checkpoints", () => {
  it("lists model files and compares a version with the one before", async () => {
    registry({ "GET /api/commits": { commits } });
    const compare = vi.fn();
    render(<ModelsPanel projectId="p1" onCompareWeights={compare} />);
    const row = await screen.findByTestId("row-p1/m.safetensors");
    await userEvent.click(row);
    const panel = screen.getByRole("complementary", { name: "m.safetensors" });
    expect(within(panel).getByRole("link", { name: "run r1" })).toHaveAttribute("href", "/?tab=runs&run=r1");
    await userEvent.click(within(panel).getByRole("button", { name: "Compare c3aaaaa with previous" }));
    expect(compare).toHaveBeenCalledWith(first.hash, third.hash, "m.safetensors");
    await userEvent.click(within(panel).getByRole("button", { name: "Close details" }));
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("copes with no project, no time, no models and a failure", async () => {
    registry({ "GET /api/commits": { commits: [{ ...first, project_name: undefined, timestamp: null }] } });
    const view = render(<ModelsPanel projectId={null} onCompareWeights={vi.fn()} />);
    expect(await screen.findByText("—")).toBeInTheDocument();
    view.unmount();
    registry({ "GET /api/commits": { commits: [] } });
    const empty = render(<ModelsPanel projectId={null} onCompareWeights={vi.fn()} />);
    expect(await screen.findByText("No model checkpoints yet")).toBeInTheDocument();
    empty.unmount();
    registry({ "GET /api/commits": [500, {}] });
    render(<ModelsPanel projectId={null} onCompareWeights={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 500");
  });
});

describe("lineage", () => {
  const improvers = [
    { id: "imp-parent-00", project_id: "p1", manifest_object_id: "m", parent_id: null, created_by: null, created_at: null },
    { id: "imp-child-000", project_id: "p1", manifest_object_id: "m", parent_id: "imp-parent-00", created_by: "bot", created_at: null },
  ];
  const routes = {
    "GET /api/commits": { commits },
    "GET /api/runs": { runs: [run("r1", { name: "sweep", parent_run_id: "r0" }), run("r0")] },
    "GET /api/improvers": { improvers },
    "GET /api/change-sets": { change_sets: [{ id: "change-00001", improver_id: "imp-parent-00", status: "applied" }] },
  };
  const panel = () => screen.getByRole("complementary", { name: "Connections" });
  const pick = (name: RegExp) => userEvent.click(screen.getAllByRole("button", { name }).at(-1)!);

  it("shows only recorded relations, in all three views", async () => {
    window.history.replaceState(null, "", `/?v=${third.hash}`);
    registry(routes);
    render(<LineagePanel projectId={null} />);
    await screen.findByRole("tab", { name: "Versions" });
    expect(within(panel()).getByRole("link", { name: "sweep" })).toHaveAttribute("href", "/?tab=runs&run=r1");
    expect(within(panel()).getByText(/c2aaaaa message/)).toBeInTheDocument();
    await pick(/message c1aaaaaaaa/);
    expect(within(panel()).getByText("Child")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Runs" }));
    expect(screen.queryByRole("complementary")).toBeNull();
    await pick(/sweep/);
    expect(within(panel()).getByText("Ancestor run")).toBeInTheDocument();
    expect(within(panel()).getByText(/c3aaaaa message/)).toBeInTheDocument();
    await pick(/r0/);
    expect(within(panel()).getByText("Child run")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Improver" }));
    await pick(/imp-pare/);
    expect(within(panel()).getByText("Self-edit (applied)")).toBeInTheDocument();
    expect(within(panel()).getByText("Child")).toBeInTheDocument();
    await pick(/imp-chil/);
    expect(within(panel()).getByText("Parent")).toBeInTheDocument();
    await userEvent.click(within(panel()).getByRole("button", { name: "Close details" }));
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("says when nothing is connected, recorded or reachable", async () => {
    window.history.replaceState(null, "", "/?v=unknown");
    registry({ ...routes, "GET /api/commits": { commits: [] }, "GET /api/runs": { runs: [] } });
    const view = render(<LineagePanel projectId="p1" />);
    expect(await screen.findByText("Nothing else is recorded as connected to this.")).toBeInTheDocument();
    expect(screen.getByText("Nothing recorded yet.")).toBeInTheDocument();
    view.unmount();
    registry({ "GET /api/commits": [500, {}] });
    render(<LineagePanel projectId={null} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 500");
  });
});

describe("overview", () => {
  const data = { health: null, refs: {}, commits: [], stats: null, error: null };
  const routes = {
    "GET /api/runs": { runs: [run("run-failed-1", { status: "failed" }), run("run-named-22", { name: "good" })] },
    "GET /api/projects": { projects: [project] },
    "GET /api/canary-results": { canary_results: [{ id: 1, improver_id: "improver1", passed: false }, { id: 2, improver_id: "i", passed: true }] },
    "GET /api/events": { events: [{ id: 3, payload: { type: "metric_jump" } }, { id: 4, payload: {} }] },
  };

  it("warns, counts and links to the next step", async () => {
    openVault({ status: status({ modified: ["a"] }), log: envelope({ commits: [{ short: "abc", message: "last", timestamp: "" }] }) });
    registry(routes);
    render(<OverviewPanel data={data} loading={false} projectId="p1" lite={false} />);
    const warnings = await screen.findByRole("region", { name: "Warnings" });
    expect(within(warnings).getByRole("link", { name: "Run run-fail failed" })).toBeInTheDocument();
    expect(within(warnings).getByRole("link", { name: "Canary failed for improver improver" })).toBeInTheDocument();
    expect(within(warnings).getByRole("link", { name: "Anomaly: metric jump" })).toBeInTheDocument();
    expect(within(warnings).getByRole("link", { name: "Anomaly: unknown" })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Review and commit" })).toHaveAttribute("href", "/repo?view=changes");
    expect(screen.getByText("Last version abc: last")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Recent runs" })).getByRole("link", { name: "good" })).toBeInTheDocument();
  });

  it.each([
    [status({ queued: 3 }), "Send them"],
    [status(), "See the history"],
    [envelope(null, false, { code: "validation", message: "x" }), "Open the repository"],
  ])("suggests the next step for %#", async (answer, action) => {
    openVault({ status: answer });
    registry({});
    render(<OverviewPanel data={null} loading projectId={null} lite={false} />);
    expect(await screen.findByRole("link", { name: action })).toBeInTheDocument();
  });

  it("asks for a vault first, and stays local in AV Lite", async () => {
    fakeAv();
    const fetchMock = registry({});
    render(<OverviewPanel data={null} loading={false} projectId={null} lite />);
    expect(await screen.findByRole("link", { name: "Choose a vault" })).toHaveAttribute("href", "/vaults");
    expect(screen.queryByRole("region", { name: "Recent runs" })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("metrics and benchmarks", () => {
  const props = { commits: [], refs: {}, loading: false, error: null, projectId: "p1" };

  it("compares ticked runs in the open folder", async () => {
    const ran = openVault();
    registry({ "GET /api/runs": { runs: [run("run-one-000", { name: "one" }), run("run-two-000")] } });
    render(<MetricsScreen {...props} />);
    await userEvent.click(await screen.findByRole("tab", { name: "Compare runs" }));
    await userEvent.click(await screen.findByLabelText("Compare run run-one-"));
    await userEvent.click(screen.getByLabelText("Compare run run-two-"));
    await userEvent.click(screen.getByLabelText("Compare run run-two-"));
    expect(await screen.findByRole("button", { name: "Compare 1 selected" })).toBeDisabled();
    await userEvent.click(screen.getByLabelText("Compare run run-two-"));
    await userEvent.click(screen.getByRole("button", { name: "Compare 2 selected" }));
    await waitFor(() => expect(ran).toContain("compare runs -- run-one-000 run-two-000"));
  });

  it("gives the command that writes a report", async () => {
    const write = vi.fn();
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: write } });
    registry({ "GET /api/runs": [500, {}] });
    const view = render(<MetricsScreen {...props} />);
    expect(screen.queryByRole("tab", { name: "Compare runs" })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Benchmarks" }));
    await userEvent.click(screen.getByRole("button", { name: "Copy command" }));
    expect(write).toHaveBeenCalledWith("av benchmark --save-json results.json");
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Read about the options" });
    expect(link).toHaveAttribute("href", BENCHMARK_DOCS);
    await userEvent.click(link);
    view.unmount();

    const opened = vi.fn();
    fakeAv({}, { open_external: opened });
    render(<MetricsScreen {...props} />);
    await userEvent.click(screen.getByRole("tab", { name: "Benchmarks" }));
    await userEvent.click(screen.getByRole("link", { name: "Read about the options" }));
    expect(opened).toHaveBeenCalledWith({ url: BENCHMARK_DOCS });
    await userEvent.click(screen.getByRole("tab", { name: "Compare runs" }));
    expect(await screen.findByText("No runs to compare yet.")).toBeInTheDocument();
  });
});
