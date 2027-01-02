import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MigratePage from "@/areas/integrations/MigrateScreen";
import { move, size } from "@/areas/integrations/migrate";
import { browser, desktop, envelope } from "../../components/__tests__/helpers";
import { fakeAv } from "../../components/__tests__/fakeAv";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }), usePathname: () => "/migrate" }));

beforeEach(() => window.localStorage.setItem("av.onboarded", "1"));

const failed = (code: string, message: string, data?: unknown) => ({
  code: 30, stdout: JSON.stringify({ ok: false, data: {}, error: { code, message, data } }), stderr: "",
});

const plan = { id: "mig_1", source: { platform: "git", location: "C:/old" }, revisions: 3, files: 4, bytes: 2048,
  refs: ["heads/main"], left_out: [{ path: "x.tmp", reason: "ignored" }],
  warnings: [{ message: "a link", item: "l" }, { message: "big" }], estimate: { seconds: [1, 2] } };
const report = { id: "mig_1", state: "finalised", counts: { fully_preserved: 4, failed: 0 }, commits: 3, bytes: 2 * 1024 ** 3,
  refs: {}, open: [{ path: "a", state: "referenced", reason: "left there" }], secrets: [], health: { score: 88, open: [] } };
const tab = (user: ReturnType<typeof userEvent.setup>, name: string) => user.click(screen.getByRole("tab", { name }));
const paused = { ...report, state: "paused", health: undefined, open: [], secrets: [{ path: "k.pem", line: 1, kind: "private key" }] };

const button = (name: string) => screen.getByRole("button", { name });
const press = (user: ReturnType<typeof userEvent.setup>, name: string) => user.click(button(name));

describe("Migrate in the desktop app", () => {
  it("continues or cancels a move that stopped, and opens a finished project", async () => {
    let resumed = false;
    const ran = fakeAv({
      "migrate guided C:/old --dry-run": envelope({ plan, into: "C:/old" }),
      "migrate guided C:/old --yes": envelope({ ...report, state: "paused", health: undefined }),
      "migrate resume mig_1 --into C:/old": () => {
        resumed = true;
        return envelope(report);
      },
      "migrate cancel mig_1 --into C:/old": envelope({ id: "mig_1" }),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    await press(user, "Start");
    await press(user, "Cancel");
    expect(await screen.findByText("Cancelled. What it had added is removed.")).toBeInTheDocument();
    await press(user, "Look");
    await press(user, "Start");
    await press(user, "Continue");
    await press(user, "Open project");
    expect(resumed).toBe(true);
    expect(push).toHaveBeenCalledWith("/repo");
    expect(ran).toContain("migrate cancel mig_1 --into C:/old");
  });

  it("uses a sign-in this computer has, and says so when there is none", async () => {
    let logins: unknown[] = [];
    const ran = fakeAv({
      "connection import --list": () => envelope({ logins }),
      "connection import --use-login hf": () => {
        logins = [{ name: "hf", title: "Hugging Face", added: true, already: true }];
        return envelope({ logins });
      },
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("button", { name: "Show sign-ins" }));
    expect(await screen.findByText("No sign-in of a supported tool found")).toBeInTheDocument();
    logins = [{ name: "hf", title: "Hugging Face", added: false, already: false }];
    await press(user, "Show sign-ins");
    await user.click(await screen.findByRole("button", { name: "Use hf" }));
    expect(await screen.findByText("in use")).toBeInTheDocument();
    expect(ran).toContain("connection import --use-login hf");
  });

  it("explains the result: health by part, why, and side by side", async () => {
    const sides = { files: { source: 4, result: 3 }, revisions: { source: 3, result: 3 }, refs: { source: 1, result: 1 },
      bytes: { source: 9, result: 8 }, renamed: { "tags/v 1": "refs/tags/v-1" }, not_copied: ["big.bin"] };
    const ran = fakeAv({
      "migrate guided C:/old --dry-run": envelope({ plan, into: "C:/old" }),
      "migrate guided C:/old --yes": envelope({ ...report, health: { score: 88, open: 1, parts: { completeness: 75 } } }),
      "migrate report mig_1 --into C:/old --explain a": envelope({ path: "a",
        history: [{ revision: "abc", state: "preserved", reason: "copied", verified: true },
          { revision: "def", state: "referenced", reason: "left there", verified: false }] }),
      "migrate report mig_1 --into C:/old --compare": envelope(sides),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    await press(user, "Start");
    expect(await screen.findByText("completeness: 75 of 100")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Why is a file as it is?"), "a");
    await press(user, "Why?");
    expect(await screen.findByText("abc: preserved, copied, checked")).toBeInTheDocument();
    expect(screen.getByText("def: referenced, left there, not checked")).toBeInTheDocument();
    await press(user, "Side by side");
    expect(await screen.findByText("tags/v 1 is now refs/tags/v-1")).toBeInTheDocument();
    expect(screen.getByText("Not copied: big.bin")).toBeInTheDocument();
    expect(ran).toContain("migrate report mig_1 --into C:/old --compare");
  });

  it("takes a folder or a certificate from the file dialog and from a drop", async () => {
    let drop: (event: { payload: unknown }) => void = () => undefined;
    let chosen: string | null = "C:/picked";
    const invoke = desktop({ "plugin:dialog|open": () => chosen, "plugin:event|listen": 7 });
    window.__TAURI_INTERNALS__!.transformCallback = (callback) => {
      drop = callback;
      return 1;
    };
    const user = userEvent.setup();
    render(<MigratePage />);
    const location = await screen.findByLabelText("Folder or address");
    await press(user, "Choose folder…");
    await waitFor(() => expect(location).toHaveValue("C:/picked"));
    chosen = null;
    await press(user, "Choose folder…");
    expect(location).toHaveValue("C:/picked");
    act(() => drop({ payload: { paths: ["C:/dropped"] } }));
    expect(location).toHaveValue("C:/dropped");
    act(() => drop({ payload: {} }));
    expect(location).toHaveValue("C:/dropped");
    await user.click(screen.getByRole("tab", { name: "Certificate" }));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("plugin:event|unlisten", { event: "tauri://drag-drop", eventId: 7 }));
    const file = screen.getByLabelText("Certificate file");
    await press(user, "Choose file…");
    expect(file).toHaveValue("");
    chosen = "C:/p.avcert.json";
    await press(user, "Choose file…");
    await waitFor(() => expect(file).toHaveValue("C:/p.avcert.json"));
    act(() => drop({ payload: { paths: ["C:/other.avcert.json"] } }));
    expect(file).toHaveValue("C:/other.avcert.json");
  });

  it("shows the plan in five tabs", async () => {
    const full = { ...plan, data_path: [{ step: "source", where: "https://h/x", encrypted: true },
      { step: "sign-in address", where: "http://h", encrypted: false }, { step: "target", where: "this computer", encrypted: null }],
      advice: { mode: "history", why: "it is small", adapter: "git", confidence: [{ what: "files", confidence: "exact", why: "hashed" }],
        not_taken: ["hooks"], needs: ["read access"], downtime: "none" } };
    const views = { tree: { "heads/main": { "data/": 3, "train.py": 1 } }, graph: "graph TD", impact: [{ file: "ci.yml", lines: [2, 3] }],
      dependencies: { nodes: [{ id: "root", kind: "project", name: "old" }, { id: "dvc", kind: "data", name: "data.dvc" }] },
      conflicts: [{ kind: "name", name: "heads/a b", reason: "is called a-b here" }] };
    fakeAv({ "migrate guided C:/old --dry-run": envelope({ plan: full, into: "C:/old", views }) });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    expect(await screen.findByText("Recommended: history, because it is small.")).toBeInTheDocument();
    expect(screen.getByText("files: exact (hashed)")).toBeInTheDocument();
    expect(screen.getByText("Not taken over: hooks")).toBeInTheDocument();
    await tab(user, "Structure");
    expect(screen.getByText("data/ (3 files)")).toBeInTheDocument();
    await tab(user, "Dependencies");
    expect(screen.getByText("graph TD")).toBeInTheDocument();
    expect(screen.getByText("data: data.dvc")).toBeInTheDocument();
    expect(screen.getByText("ci.yml: line 2, 3")).toBeInTheDocument();
    await tab(user, "Conflicts");
    expect(screen.getByText("heads/a b: is called a-b here")).toBeInTheDocument();
    await tab(user, "Privacy");
    expect(screen.getByText("source: https://h/x (encrypted)")).toBeInTheDocument();
    expect(screen.getByText("sign-in address: http://h (not encrypted)")).toBeInTheDocument();
    expect(screen.getByText("target: this computer (stays on this computer)")).toBeInTheDocument();
  });

  it("says when there is nothing to show in a tab", async () => {
    fakeAv({ "migrate guided C:/old --dry-run": envelope({ plan: { ...plan, left_out: [] }, into: "C:/old" }) });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    await screen.findByText("Plan: git");
    await tab(user, "Dependencies");
    expect(screen.getByText("No file here names the old tool.")).toBeInTheDocument();
    await tab(user, "Conflicts");
    expect(screen.getByText("No conflicts.")).toBeInTheDocument();
    await tab(user, "Privacy");
    await tab(user, "Structure");
    expect(screen.queryByRole("list", { name: /Folders of/ })).not.toBeInTheDocument();
  });

  it("reports progress while it moves", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let finish: (value: unknown) => void = () => undefined;
    let asked = 0;
    const slow = new Promise((resolve) => (finish = resolve));
    const rows = [
      () => { throw new Error("not a repository yet"); },
      () => envelope({ migrations: [] }),
      () => envelope({ migrations: [{ id: "mig_1", state: "running", done: 0, revisions: 3, source: {}, bytes: 1 }] }),
      () => envelope({ migrations: [{ id: "mig_1", state: "running", done: 2, revisions: 3, failed: 1, retries: 4, source: {}, bytes: 1 }] }),
    ];
    fakeAv({
      "migrate guided C:/old --dry-run": envelope({ plan, into: "C:/old" }),
      "migrate guided C:/old --yes": () => slow as never,
      "migrate status": () => rows[Math.min(asked++, rows.length - 1)](),
    });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    await screen.findByText("Plan: git");
    await press(user, "Start");
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(screen.getByRole("status", { name: "Progress" })).toHaveTextContent("0 of 3 revisions, 0.0 per second");
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByRole("status", { name: "Progress" }).textContent).toMatch(/2 of 3 revisions.*seconds left, 4 requests tried again, 1 files failed/);
    finish(envelope(report));
    expect(await screen.findByText("Moved")).toBeInTheDocument();
    vi.useRealTimers();
  });

  it("looks, plans, moves and offers what comes after", async () => {
    const ran = fakeAv({
      "migrate guided C:/old --dry-run": envelope({ plan, into: "C:/old" }),
      "migrate guided C:/old --yes": envelope(report),
      "migrate suggest": envelope({ files: ["train.py"] }),
      "migrate certificate show": envelope({ body: { result: "complete" } }),
      "migrate rollback": envelope({}),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    expect(await screen.findByText("Plan: git")).toBeInTheDocument();
    await tab(user, "Conflicts");
    expect(screen.getByText("x.tmp: ignored")).toBeInTheDocument();
    await press(user, "Start");
    expect(await screen.findByText("Moved")).toBeInTheDocument();
    expect(screen.getByText(/health 88 of 100/)).toBeInTheDocument();
    expect(screen.getByText("a: left there")).toBeInTheDocument();
    await press(user, "Show setup changes");
    expect(await screen.findByText(/train\.py/)).toBeInTheDocument();
    await press(user, "Make the changes");
    expect(await screen.findByText(/undoes it/)).toBeInTheDocument();
    await press(user, "Certificate");
    await waitFor(() => expect(ran).toContain("migrate certificate show mig_1"));
    await press(user, "Undo");
    expect(await screen.findByText("Taken back.")).toBeInTheDocument();
    expect(ran).toContain("migrate rollback mig_1 --into C:/old --yes");
  });

  it("stops at a secret and offers the three choices", async () => {
    const ran = fakeAv({
      "migrate guided C:/old --dry-run": envelope({ plan: { ...plan, left_out: [], warnings: [], refs: [], estimate: undefined }, into: "C:/new" }),
      "migrate guided C:/old --yes": failed("migration_incomplete", "secrets", paused),
      "migrate resume": envelope(report),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await user.type(screen.getByLabelText("Into (optional)"), "C:/new");
    await press(user, "Look");
    await press(user, "Start");
    expect(await screen.findByText("k.pem line 1: private key")).toBeInTheDocument();
    await press(user, "Blank the secrets");
    expect(await screen.findByText("Moved")).toBeInTheDocument();
    expect(ran).toContain("migrate resume mig_1 --into C:/new --on-secret redact");
  });

  it("pauses a running move", async () => {
    let finish = () => {};
    const ran = fakeAv({
      "migrate guided C:/old --dry-run": envelope({ plan, into: "C:/old" }),
      "migrate guided C:/old --yes": () => new Promise((resolve) => (finish = () => resolve(envelope(report)))) as never,
      "migrate status": envelope({ migrations: [{ id: "mig_1", state: "running" }] }),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.type(await screen.findByLabelText("Folder or address"), "C:/old");
    await press(user, "Look");
    await press(user, "Start");
    expect(await screen.findByText("Working…")).toBeInTheDocument();
    await press(user, "Pause");
    await waitFor(() => expect(ran).toContain("migrate pause mig_1 --into C:/old"));
    finish();
    expect(await screen.findByText("Moved")).toBeInTheDocument();
  });

  it("finds projects on this computer and moves several", async () => {
    let found = [
      { path: "C:/a", source: "git", bytes: 10, in_av: true },
      { path: "C:/b", source: "mlflow", bytes: 3 * 1024 ** 2, in_av: false },
    ];
    const ran = fakeAv({
      "migrate scan": () => envelope({ found }),
      "migrate C:/a C:/b": failed("migration_incomplete", "1 of 2 did not finish",
        { projects: [{ location: "C:/a", state: "finalised" }, { location: "C:/b", state: "failed", error: "no" }] }),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await screen.findByLabelText("Folder or address");
    await press(user, "Find on this computer");
    const list = await screen.findByRole("list", { name: "Found on this computer" });
    const boxes = within(list).getAllByRole("checkbox");
    await user.click(boxes[0]);
    await user.click(boxes[1]);
    await user.click(boxes[1]);
    await press(user, "Use this one");
    expect(screen.getByLabelText("Folder or address")).toHaveValue("C:/a");
    await press(user, "Find on this computer");
    for (const box of await screen.findAllByRole("checkbox")) await user.click(box);
    await press(user, "Move 2 projects");
    expect(await screen.findByRole("list", { name: "Projects" })).toHaveTextContent("failed: C:/b no");
    expect(ran).toContain("migrate scan C:/a");
    found = [];
    await press(user, "Find on this computer");
    expect(await screen.findByText("Nothing found")).toBeInTheDocument();
  });

  it("shows what was moved into a folder", async () => {
    let migrations = [{ id: "mig_1", state: "finalised", source: { platform: "git", location: "C:/old" }, bytes: 1 }];
    const ran = fakeAv({
      "migrate status": () => envelope({ migrations }),
      "migrate report": envelope({ id: "mig_1" }),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("tab", { name: "Moved here" }));
    await user.type(screen.getByLabelText("Project folder"), "C:/p");
    await press(user, "Show");
    await user.click(await screen.findByTestId("row-mig_1"));
    for (const name of ["Report", "Fetch what is new", "Check again", "Undo"]) await press(user, name);
    await waitFor(() => expect(ran).toContain("migrate rollback mig_1 --yes --into C:/p"));
    migrations = [];
    await press(user, "Show");
    expect(await screen.findByText("Nothing was migrated into this folder")).toBeInTheDocument();
  });

  it("switches the bridges", async () => {
    let on = false;
    const ran = fakeAv({
      "bridge status": () => envelope({ "git-lfs": { active: on, repo: "" }, dvc: { active: false, repo: "" } }),
      "bridge setup": () => ((on = true), envelope({})),
      "bridge remove": () => ((on = false), envelope({})),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("tab", { name: "Keep your tools" }));
    await user.type(screen.getByLabelText("Project folder"), "C:/p");
    await press(user, "Show");
    await user.click(await screen.findByRole("button", { name: "Switch Git LFS on" }));
    await user.click(await screen.findByRole("button", { name: "Switch Git LFS off" }));
    await screen.findByRole("button", { name: "Switch Git LFS on" });
    expect(ran).toContain("bridge setup git-lfs --yes");
    expect(ran).toContain("bridge remove git-lfs");
    await press(user, "Show the MLflow address");
    await waitFor(() => expect(ran).toContain("bridge setup mlflow --yes"));
  });

  it("checks a certificate and saves it without names", async () => {
    const ran = fakeAv({ "migrate certificate verify": envelope({ result: "complete" }) });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("tab", { name: "Certificate" }));
    await user.type(screen.getByLabelText("Certificate file"), "C:/c.json");
    await press(user, "Check");
    expect(await screen.findByText("Unchanged and signed.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Save a copy to (optional)"), "C:/d.json");
    await press(user, "Save");
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(ran).toContain("migrate certificate export C:/c.json C:/d.json");
    await press(user, "Save with names hidden");
    expect(await screen.findByText("Saved with names hidden.")).toBeInTheDocument();
    expect(ran).toContain("migrate certificate export C:/c.json C:/d.json --hide-names");
  });

  it("lists, approves and repeats organisation jobs", async () => {
    let jobs = [
      { id: "job-1", state: "awaiting_approval", source: "git:a", target_project: "p", owner: "o", plan_hash: "h1" },
      { id: "job-2", state: "failed", source: "git:b", target_project: "q", owner: "o", plan_hash: "h2" },
    ];
    const ran = fakeAv({ "migrate org job list": () => envelope({ jobs }), "migrate org": envelope({ note: "answered" }) });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("tab", { name: "Organisation" }));
    await user.type(screen.getByLabelText("Project folder"), "C:/p");
    await press(user, "Show jobs");
    await user.click(await screen.findByTestId("row-job-1"));
    for (const name of ["Plan and history", "Approve", "Reject"]) await press(user, name);
    await user.click(screen.getByTestId("row-job-2"));
    await press(user, "Run again");
    await press(user, "Batches");
    await waitFor(() => expect(ran).toContain("migrate org batch list"));
    await press(user, "Dry run");
    await waitFor(() => expect(ran).toContain("migrate org dry-run"));
    await press(user, "Summary");
    await waitFor(() => expect(ran).toContain("migrate org summary"));
    expect(ran).toContain("migrate org approve job-1 --plan-hash h1");
    expect(ran).toContain("migrate org retry job-2");
    jobs = [];
    await press(user, "Show jobs");
    expect(await screen.findByText("No jobs")).toBeInTheDocument();
  });

  it("shows connections, tries new rules and grants the suggested rights", async () => {
    const jobs = [{ id: "job-1", state: "done", source: "git:a", target_project: "p", owner: "o", plan_hash: "h" }];
    const ran = fakeAv({ "migrate org job list": envelope({ jobs }), "migrate org": envelope({}), "policy company test": envelope({ refused: [] }) });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("tab", { name: "Organisation" }));
    await user.type(screen.getByLabelText("Project folder"), "C:/p");
    await press(user, "Connections and regions");
    await user.type(screen.getByLabelText("New rules file"), "r.json");
    await user.type(screen.getByLabelText("Plan file to try them on"), "plan.json");
    await press(user, "Test the rules");
    await press(user, "Show jobs");
    await user.click(await screen.findByTestId("row-job-1"));
    await press(user, "Suggested rights");
    await press(user, "Grant them");
    await waitFor(() => expect(ran).toContain("migrate org permissions apply job-1 --yes"));
    expect(ran).toEqual(expect.arrayContaining(["migrate org connection list", "policy company test r.json --plan plan.json",
      "migrate org permissions show job-1"]));
  });

  it("lists the organisation's certificates and opens one", async () => {
    let certificates = [{ id: "c1", result: "complete", project: "p", signer: "aa:bb" }];
    const ran = fakeAv({
      "migrate org certificates c1": envelope({ result: "complete" }),
      "migrate org certificates": () => envelope({ certificates }),
      "migrate org job list": envelope({ jobs: [] }),
    });
    const user = userEvent.setup();
    render(<MigratePage />);
    await user.click(await screen.findByRole("tab", { name: "Organisation" }));
    await user.type(screen.getByLabelText("Project folder"), "C:/p");
    await press(user, "All certificates");
    await user.click(await screen.findByTestId("row-c1"));
    await waitFor(() => expect(ran).toContain("migrate org certificates c1"));
    certificates = [];
    await press(user, "All certificates");
    expect(await screen.findByText("No certificates")).toBeInTheDocument();
  });
});

describe("Migrate in a browser", () => {
  it("says where it runs", async () => {
    browser();
    render(<MigratePage />);
    expect(await screen.findByText("Migrating a folder needs the desktop app or `av migrate`.")).toBeInTheDocument();
  });
});

describe("the helpers", () => {
  it("reports an error that came without a report", async () => {
    fakeAv({ "migrate x": failed("validation", "no such folder"), "migrate y": envelope(null) });
    await expect(move(["migrate", "x"])).rejects.toThrow("validation: no such folder");
    await expect(move(["migrate", "y"])).rejects.toThrow("gave no report");
    expect(size(1)).toBe("1 KB");
  });
});
