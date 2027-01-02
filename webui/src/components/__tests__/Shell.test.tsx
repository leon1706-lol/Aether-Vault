import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppShell, PALETTE_EVENT, REFRESH_EVENT } from "../AppShell";
import { CommandPalette } from "../CommandPalette";
import { Sidebar, sidebarState } from "../Sidebar";
import { DataTable } from "@/ui/DataTable";
import { Drawer } from "@/ui/Drawer";
import { StatusPill } from "@/ui/StatusPill";
import { SubNav } from "@/ui/SubNav";
import { NAV, navFor, navItem, TAB_TITLES } from "@/lib/navigation";
import { forgetRepo, folderName, openedAt, recentRepos, rememberRepo, selectProject, storedProject } from "@/lib/recent";
import { browser, registry } from "./helpers";
import { openVault } from "./fakeAv";

const project = { project_id: "p1", project_name: "vision", commit_count: 3, last_push: null };

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  browser();
  vi.unstubAllGlobals();
});

describe("navigation", () => {
  const ids = (audience: Parameters<typeof navFor>[0]) => navFor(audience).map((i) => i.id);

  it("shows each audience its own destinations", () => {
    expect(ids({ desktop: true, lite: false, admin: true })).toEqual(NAV.map((i) => i.id));
    expect(ids({ desktop: false, lite: false, admin: false })).not.toEqual(expect.arrayContaining(["repository"]));
    expect(ids({ desktop: false, lite: false, admin: false })).not.toContain("admin");
    const lite = navFor({ desktop: true, lite: true, admin: false });
    expect(lite.map((i) => i.id)).toEqual(["dashboard", "vaults", "repository", "commits", "branches", "storage", "driver", "migrate", "commands", "plugins", "settings"]);
    expect(lite.find((i) => i.id === "commits")).toMatchObject({ href: "/repo?view=history", tab: undefined });
    expect(navItem("runs")?.group).toBe("Experiments");
    expect(TAB_TITLES.projects).toBe("Vaults");
    expect(TAB_TITLES.models).toBe("Models & Checkpoints");
  });
});

describe("remembered folders and project", () => {
  it("keeps the newest ten, forgets one and survives broken entries", () => {
    for (let i = 0; i < 12; i++) rememberRepo(`C:/r${i}`);
    expect(recentRepos()).toHaveLength(10);
    expect(recentRepos()[0]).toBe("C:/r11");
    expect(openedAt()["C:/r11"]).toBeTruthy();
    expect(forgetRepo("C:/r11")[0]).toBe("C:/r10");
    expect(window.localStorage.getItem("av.repo")).toBeNull();
    window.localStorage.setItem("av.repo", "C:/r2");
    forgetRepo("C:/r10");
    expect(window.localStorage.getItem("av.repo")).toBe("C:/r2");
    window.localStorage.setItem("av.recentRepos", "{");
    window.localStorage.setItem("av.openedRepos", "1");
    expect(recentRepos()).toEqual([]);
    expect(openedAt()).toEqual({});
    selectProject(project);
    expect(storedProject()).toEqual(project);
    selectProject(null);
    expect(storedProject()).toBeNull();
    expect(folderName("C:\\a\\b\\")).toBe("b");
    expect(folderName("/")).toBe("/");
  });
});

describe("sidebar", () => {
  const state = { compact: false, closed: [] as string[] };

  it("folds groups, collapses and marks the current screen", async () => {
    const change = vi.fn();
    const { rerender } = render(<Sidebar active="runs" state={state} onChange={change} />);
    expect(screen.getByRole("link", { name: "Runs" })).toHaveAttribute("aria-current", "page");
    await userEvent.click(screen.getByRole("button", { name: "Experiments" }));
    expect(change).toHaveBeenLastCalledWith({ compact: false, closed: ["Experiments"] });
    rerender(<Sidebar active="runs" state={{ compact: false, closed: ["Experiments"] }} onChange={change} />);
    expect(screen.queryByRole("link", { name: "Runs" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Experiments" }));
    expect(change).toHaveBeenLastCalledWith({ compact: false, closed: [] });
    await userEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(change).toHaveBeenLastCalledWith({ compact: true, closed: ["Experiments"] });
    // Compact has no headings to open a folded group with, so everything shows.
    rerender(<Sidebar active="runs" state={{ compact: true, closed: ["Experiments"] }} onChange={change} />);
    expect(screen.getByRole("link", { name: "Runs" })).toHaveAttribute("title", "Runs");
    expect(screen.getByRole("button", { name: "Expand sidebar" })).toBeInTheDocument();
  });

  it("offers the admin console only to an account with a platform role", async () => {
    window.localStorage.setItem("av.session", "1");
    registry({ "POST /api/account/refresh": { access_token: "a", expires_in: 60 }, "GET /api/account/me": { platform_role: "admin" } });
    render(<Sidebar active="" state={state} onChange={() => {}} />);
    expect(await screen.findByRole("link", { name: "Admin Console" })).toHaveAttribute("href", "/admin");
  });

  it("stays without it when the account has none or the question fails", async () => {
    window.localStorage.setItem("av.session", "1");
    const fetchMock = registry({ "POST /api/account/refresh": { access_token: "a", expires_in: 60 }, "GET /api/account/me": [500, {}] });
    render(<Sidebar active="" state={state} onChange={() => {}} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("link", { name: "Admin Console" })).toBeNull();
  });

  it("reads the saved shape, and starts compact in a narrow window", () => {
    window.innerWidth = 900;
    expect(sidebarState()).toEqual({ compact: true, closed: [] });
    window.localStorage.setItem("av.sidebar", "{");
    expect(sidebarState().compact).toBe(true);
    window.localStorage.setItem("av.sidebar", JSON.stringify({ compact: false, closed: ["Models"] }));
    expect(sidebarState()).toEqual({ compact: false, closed: ["Models"] });
    window.localStorage.setItem("av.sidebar", JSON.stringify({ compact: "no" }));
    window.innerWidth = 500;
    expect(sidebarState().compact).toBe(false);
    window.innerWidth = 1024;
  });
});

describe("shell", () => {
  const health = { "GET /api/health": { status: "ok", version: "9.9.9" } };

  it("frames a screen, asks for health itself and reacts to the keys", async () => {
    const fetchMock = registry(health);
    window.innerWidth = 1280;
    selectProject(project);
    render(<AppShell active="account" title="Account"><input aria-label="field" /></AppShell>);
    await userEvent.click(await screen.findByRole("button", { name: "Server Online: connection details" }));
    expect(screen.getByText(/v9\.9\.9/)).toBeInTheDocument();
    // A screen that reloads its own data cancels the event, and only the server is asked again.
    const own = vi.fn((e: Event) => e.preventDefault());
    window.addEventListener(REFRESH_EVENT, own);
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(own).toHaveBeenCalled();
    window.removeEventListener(REFRESH_EVENT, own);

    fireEvent.keyDown(window, { key: "b", ctrlKey: true });
    expect(JSON.parse(window.localStorage.getItem("av.sidebar")!).compact).toBe(true);
    expect(document.querySelector(".sidebar")).toHaveClass("compact");

    fireEvent.keyDown(screen.getByLabelText("field"), { key: "?" });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.keyDown(window, { key: "x" });
    fireEvent.keyDown(window, { key: "?" });
    await userEvent.click(within(screen.getByRole("dialog", { name: "Keyboard shortcuts" })).getByRole("button", { name: "Close" }));
    fireEvent.keyDown(window, { key: "?" });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(document.querySelector(".sidebar")).toHaveClass("open");
    await userEvent.click(screen.getByRole("button", { name: "Close navigation" }));
    expect(document.querySelector(".sidebar")).not.toHaveClass("open");

    const asked = vi.fn();
    window.addEventListener(PALETTE_EVENT, asked);
    await userEvent.click(screen.getByRole("button", { name: "Search screens and commands" }));
    expect(asked).toHaveBeenCalled();
    window.removeEventListener(PALETTE_EVENT, asked);

    await userEvent.click(screen.getByRole("button", { name: "Clear project filter" }));
    expect(screen.queryByText("vision")).toBeNull();
    expect(storedProject()).toBeNull();
  });

  it("says the server is offline, and shows nothing around a bare screen", async () => {
    registry({ "GET /api/health": [503, {}] });
    const view = render(<AppShell active="" title="T">x</AppShell>);
    expect(await screen.findByRole("button", { name: "Server Offline: connection details" })).toBeInTheDocument();
    view.unmount();
    const fetchMock = registry(health);
    render(<AppShell active="" title="T" bare>bare screen</AppShell>);
    expect(document.querySelector(".sidebar")).toBeNull();
    expect(screen.getByText("bare screen").closest("main")).toHaveClass("bare");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("uses what a polling screen passes in", async () => {
    const refresh = vi.fn();
    const clear = vi.fn();
    render(<AppShell active="dashboard" title="Overview" loading onRefresh={refresh} project={project} onClearProject={clear}>x</AppShell>);
    expect(screen.getByText("Connecting…")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.keyDown(window, { key: "r" });
    expect(refresh).toHaveBeenCalledTimes(2);
    await userEvent.click(screen.getByRole("button", { name: "Clear project filter" }));
    expect(clear).toHaveBeenCalled();
  });

  it("reloads the page on R when a screen has nothing of its own to refresh", () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { reload, href: "http://localhost/" });
    registry(health);
    render(<AppShell active="" title="T">x</AppShell>);
    fireEvent.keyDown(window, { key: "r" });
    expect(reload).toHaveBeenCalled();
  });

  it("names the open folder and its branch", async () => {
    openVault();
    registry(health);
    render(<AppShell active="vaults" title="Vaults">x</AppShell>);
    const current = screen.getByLabelText("Current vault");
    expect(await within(current).findByText("main")).toBeInTheDocument();
    expect(within(current).getByText("vision")).toBeInTheDocument();
    expect(within(current).getByRole("link", { name: "Switch" })).toHaveAttribute("href", "/vaults");
  });
});

describe("palette", () => {
  const press = (key: string) => fireEvent.keyDown(screen.getByLabelText("Search commands"), { key });

  it("finds folders and registry projects, moving with the arrow keys", async () => {
    openVault();
    rememberRepo("C:/work/vision");
    registry({ "GET /api/projects": { projects: [project] } });
    const go = vi.fn();
    render(<CommandPalette go={go} />);
    act(() => void window.dispatchEvent(new Event(PALETTE_EVENT)));
    const input = screen.getByLabelText("Search commands");
    await userEvent.type(input, "vault vision");
    expect(await screen.findByText("Registry project")).toBeInTheDocument();
    press("ArrowDown");
    press("ArrowDown");
    press("ArrowUp");
    press("ArrowDown");
    press("a");
    await userEvent.keyboard("{Enter}");
    expect(go).toHaveBeenLastCalledWith("/");
    expect(storedProject()?.project_id).toBe("p1");

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await userEvent.type(screen.getByLabelText("Search commands"), "vault work{Enter}");
    expect(go).toHaveBeenLastCalledWith("/repo");
  });

  it("offers no AV Main command or screen in AV Lite, and works when the registry does not answer", async () => {
    openVault();
    window.localStorage.setItem("av.edition", "lite");
    const view = render(<CommandPalette go={vi.fn()} />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.queryByRole("button", { name: /Runs/ })).toBeNull();
    await userEvent.type(screen.getByLabelText("Search commands"), "sweep");
    expect(screen.queryByText(/av sweep/)).toBeNull();
    view.unmount();
    window.localStorage.removeItem("av.edition");
    browser();
    const fetchMock = registry({ "GET /api/projects": [500, {}] });
    render(<CommandPalette go={vi.fn()} />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: /Overview/ })).toBeInTheDocument();
  });
});

describe("shared pieces", () => {
  it("switches views, closes a panel with Escape and colours a status", async () => {
    const change = vi.fn();
    const close = vi.fn();
    render(
      <>
        <SubNav label="Views" views={[["a", "A"], ["b", "B"]] as const} value="a" onChange={change} />
        <Drawer title="Row" onClose={close}><StatusPill tone="ok">fine</StatusPill></Drawer>
      </>
    );
    await userEvent.click(screen.getByRole("tab", { name: "B" }));
    expect(change).toHaveBeenCalledWith("b");
    fireEvent.keyDown(window, { key: "x" });
    fireEvent.keyDown(window, { key: "Escape" });
    await userEvent.click(screen.getByRole("button", { name: "Close details" }));
    expect(close).toHaveBeenCalledTimes(2);
    expect(screen.getByText("fine")).toHaveClass("pill-ok");
  });

  it("sorts, filters and walks a table by keyboard", async () => {
    const select = vi.fn();
    const rows = [{ id: "b", n: 2 }, { id: "a", n: 10 }];
    render(
      <DataTable label="T" filter="Find" rows={rows} rowKey={(r) => r.id} selected="a" onSelect={select}
        columns={[{ key: "id", label: "Id", value: (r) => r.id }, { key: "n", label: "N", value: (r) => r.n, render: (r) => `n=${r.n}` }]} />
    );
    const order = () => screen.getAllByRole("row").slice(1).map((r) => r.getAttribute("data-testid"));
    await userEvent.click(screen.getByRole("button", { name: "N" }));
    expect(order()).toEqual(["row-b", "row-a"]);
    await userEvent.click(screen.getByRole("button", { name: "N ↑" }));
    expect(order()).toEqual(["row-a", "row-b"]);
    await userEvent.click(screen.getByRole("button", { name: "Id" }));
    expect(order()).toEqual(["row-a", "row-b"]);
    const [first, second] = screen.getAllByRole("row").slice(1);
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(second).toHaveFocus();
    fireEvent.keyDown(second, { key: "ArrowUp" });
    expect(first).toHaveFocus();
    fireEvent.keyDown(first, { key: "ArrowUp" });
    fireEvent.keyDown(first, { key: "x" });
    fireEvent.keyDown(first, { key: "Enter" });
    await userEvent.click(second);
    expect(select.mock.calls.map((c) => c[0].id)).toEqual(["a", "b"]);
    await userEvent.type(screen.getByLabelText("Find"), "zzz");
    expect(screen.getByText("Nothing matches.")).toBeInTheDocument();
  });

  it("is only a table when rows cannot be opened", () => {
    render(<DataTable label="T" rows={[{ id: "a" }]} rowKey={(r) => r.id} columns={[{ key: "id", label: "Id", value: (r) => r.id }]} />);
    const row = screen.getAllByRole("row")[1];
    expect(row).not.toHaveAttribute("tabindex");
    fireEvent.keyDown(row, { key: "Enter" });
    expect(screen.queryByRole("searchbox")).toBeNull();
  });
});

describe("late health answers", () => {
  it.each([
    ["an answer", () => Promise.resolve(new Response("{}", { status: 200 }))],
    ["a failure", () => Promise.reject(new Error("offline"))],
  ])("drops %s that arrives after the shell is gone", async (_name, outcome) => {
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    const fetchMock = vi.fn(() => gate.then(outcome));
    vi.stubGlobal("fetch", fetchMock);
    const view = render(<AppShell active="" title="T">x</AppShell>);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    view.unmount();
    await act(async () => release());
    expect(screen.queryByText("x")).toBeNull();
  });
});
