import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LocalActions } from "../LocalActions";
import { FolderStorage, PromoteActions, RunActions, RunControls, SafetyActions } from "../LocalWorkflows";
import { ImproverPanel } from "@/areas/agents/ImproverPanel";
import { Changes, type Status } from "@/areas/vault/Changes";
import { History } from "@/areas/vault/History";
import { Maintenance } from "@/areas/vault/Maintenance";
import { Branches } from "@/areas/vault/Branches";
import { Sync } from "@/areas/vault/Sync";
import { browser, envelope, registry } from "./helpers";
import { fakeAv, openVault } from "./fakeAv";

const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const type = (label: string, text: string) => userEvent.type(screen.getByLabelText(label), text);
const ok = envelope({});
const no = envelope(null, false, { code: "validation", message: "no" });

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  browser();
  vi.unstubAllGlobals();
});

describe("local actions", () => {
  const action = <LocalActions title="Act" projectId="p1">{() => <button type="button">Go</button>}</LocalActions>;

  it("are not offered in a browser or in AV Lite", () => {
    const view = render(action);
    expect(view.container).toBeEmptyDOMElement();
    openVault();
    window.localStorage.setItem("av.edition", "lite");
    render(action);
    expect(screen.queryByRole("region", { name: "Act" })).toBeNull();
  });

  it("need an open folder that belongs to the project", async () => {
    fakeAv();
    const view = render(action);
    expect(await screen.findByText(/Open a local vault first/)).toBeInTheDocument();
    view.unmount();
    openVault({ config: envelope({ project_id: "other" }) });
    render(action);
    expect(await screen.findByText(/vision is not linked/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Go" })).toBeNull();
  });
});

describe("registry workflows", () => {
  it("promotes only after the policy said yes for that branch", async () => {
    let allowed = false;
    const verdict = (decision: string) => envelope({ dry_run: true, decision, reason: "val_loss too high" });
    const ran = openVault({ promote: () => verdict(allowed ? "allow" : "deny") });
    render(<PromoteActions hash="abc" projectId="p1" />);
    await click("Check policy");
    expect((await screen.findAllByText(/val_loss too high/)).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Promote" })).toBeDisabled();
    allowed = true;
    await click("Check policy");
    await click("Promote");
    await type("Branch to promote into", "2");
    expect(screen.getByRole("button", { name: "Promote" })).toBeDisabled();
    expect(ran).toEqual(expect.arrayContaining(["promote abc --into=main --dry-run", "promote abc --into=main"]));
  });

  it("starts and finishes runs, keeping the name when starting fails", async () => {
    let fail = true;
    const done = vi.fn();
    const ran = openVault({ "run start": () => (fail ? no : ok) });
    render(<RunControls projectId="p1" onDone={done} />);
    await screen.findByRole("button", { name: "Start run" });
    await type("Run name", "sweep");
    await click("Start run");
    expect(screen.getByLabelText("Run name")).toHaveValue("sweep");
    fail = false;
    await click("Start run");
    await waitFor(() => expect(screen.getByLabelText("Run name")).toHaveValue(""));
    await click("Start run");
    await type("Final metrics", "loss=0.2, skipped acc=0.9");
    await click("Finish run");
    await click("Finish as failed");
    expect(ran).toEqual(expect.arrayContaining(["run start -- sweep", "run start",
      "run finish --metric=loss=0.2 --metric=acc=0.9", "run finish --fail --metric=loss=0.2 --metric=acc=0.9"]));
    expect(done).toHaveBeenCalled();
  });

  it("stops a run and reads and leaves notes", async () => {
    let notes: unknown = envelope({ notes: [] });
    const ran = openVault({ "context show": () => notes as typeof ok });
    render(<RunActions runId="r1" projectId="p1" />);
    await click("Stop this run");
    await type("Reason to stop", "plateau");
    await click("Stop this run");
    await click("Read notes");
    expect(await screen.findByText("No notes yet.")).toBeInTheDocument();
    notes = envelope({ notes: [{ note: "keep lr low", ts: "2026-12-01T10:00:00" }, { note: "plain" }] });
    await click("Read notes");
    expect((await screen.findAllByText(/keep lr low/)).length).toBeGreaterThan(0);
    await type("Context note", "next time");
    await click("Add note");
    await waitFor(() => expect(screen.getByLabelText("Context note")).toHaveValue(""));
    notes = envelope(null);
    await click("Read notes");
    expect(await screen.findByText("No notes yet.")).toBeInTheDocument();
    notes = no;
    await click("Read notes");
    expect(ran).toEqual(expect.arrayContaining(["run stop -- r1", "run stop --reason=plateau -- r1", "context note -- next time"]));
  });

  it("keeps a note that could not be saved", async () => {
    openVault({ "context note": no });
    render(<RunActions runId="r1" projectId="p1" />);
    await screen.findByRole("button", { name: "Add note" });
    await type("Context note", "x");
    await click("Add note");
    expect(screen.getByLabelText("Context note")).toHaveValue("x");
  });

  it("runs canaries and freezes", async () => {
    const ran = openVault();
    render(<SafetyActions projectId="p1" onDone={vi.fn()} />);
    await screen.findByRole("button", { name: "Run canary" });
    await type("Canary name", "smoke");
    await click("Run canary");
    await click("Freeze promotions");
    await type("Freeze reason", "audit");
    await click("Freeze promotions");
    await click("Unfreeze");
    await click("Freeze status");
    expect(ran).toEqual(expect.arrayContaining(["canary run -- smoke", "freeze on", "freeze on --reason=audit", "freeze off", "freeze status"]));
  });

  it("reads the folder's storage", async () => {
    const ran = openVault();
    render(<FolderStorage projectId="p1" />);
    await click("Storage figures");
    await click("Verify repository");
    await waitFor(() => expect(ran).toEqual(expect.arrayContaining(["stats", "fsck"])));
  });

  it("acts on a self-edit from its own row", async () => {
    const change = (id: string, status: string, extra = {}) =>
      ({ id, project_id: "p1", improver_id: "base-version", status, risk: "low", created_by: null, created_at: null, ...extra });
    const changes = [change("proposed-1", "proposed"), change("approved-1", "approved"), change("applied-01", "applied"),
      change("applied-02", "applied", { improver_id: null }), change("foreign-01", "proposed", { project_id: "p9" })];
    registry({ "GET /api/improvers": { improvers: [] }, "GET /api/change-sets": { change_sets: changes } });
    const ran = openVault();
    render(<ImproverPanel projectId={null} />);
    await waitFor(async () => expect(await screen.findByRole("button", { name: "Approve proposed" })).toBeEnabled());
    expect(screen.getByRole("button", { name: "Approve foreign-" })).toBeDisabled();
    await click("Approve proposed");
    await click("Reject proposed");
    await click("Apply approved");
    await userEvent.click(screen.getByText("applied (2)"));
    for (const button of screen.getAllByRole("button", { name: "Roll back applied-" })) await userEvent.click(button);
    expect(ran).toEqual(expect.arrayContaining(["improver review --approve -- proposed-1", "improver review --reject -- proposed-1",
      "improver apply -- approved-1", "improver rollback --to=base-version", "improver rollback"]));
  });
});

const clean: Status = { branch: "main", staged: [], modified: [], deleted: [], untracked: [], removed: [], queued: 0 };

/** The repository components get `run` from the screen; this one records and answers. */
const runner = (answer = ok) => {
  const ran: string[] = [];
  const run = vi.fn(async (argv: string[]) => {
    ran.push(argv.join(" "));
    return { ok: answer.code === 0, data: {}, error: null, code: answer.code };
  });
  return { ran, run };
};

describe("changes", () => {
  it("stages and unstages several files, shows one file's change and commits with Ctrl+Enter", async () => {
    fakeAv({ "diff --working": envelope({ artifacts: [
      { path: "m", status: "changed", size_before: 1, size_after: 2, stored_new_bytes: 1, reused_pct: 0 },
      { path: "other", status: "changed", size_before: 1, size_after: 2, stored_new_bytes: 1, reused_pct: 0 }] }) });
    const { ran, run } = runner();
    render(<Changes repo="r" run={run} status={{ ...clean, staged: ["s", "t"], removed: ["gone"], modified: ["m"], untracked: ["u"] }} />);
    await click("Changes in m");
    const table = await screen.findByLabelText("Comparison");
    expect(within(table).queryByText("other")).toBeNull();
    for (const path of ["m", "u", "s", "gone"]) await userEvent.click(screen.getByLabelText(`Select ${path}`));
    await userEvent.click(screen.getByLabelText("Select gone"));
    await click("Add selected");
    await click("Unstage selected");
    await click("Unstage all");
    const message = screen.getByLabelText("Commit message");
    fireEvent.keyDown(message, { key: "Enter", ctrlKey: true });
    await userEvent.type(message, "msg");
    fireEvent.keyDown(message, { key: "Enter" });
    fireEvent.keyDown(message, { key: "a", ctrlKey: true });
    fireEvent.keyDown(message, { key: "Enter", metaKey: true });
    await waitFor(() => expect(message).toHaveValue(""));
    expect(ran).toEqual(["add -- m u", "unstage -- s", "unstage -- s t gone", "commit --message=msg"]);
  });

  it("shows nothing for an unchanged file and shelves work", async () => {
    let stashes: unknown = envelope({ stashes: [
      { id: "s1", message: "", file_count: 2, branch: "main", created_at: "2026-12-01T10:00:00" },
      { id: "s2", message: "noted", file_count: 1, branch: "main", created_at: "2026-12-01T10:00:00" }] });
    fakeAv({ "stash list": () => stashes as typeof ok, "diff --working": envelope(null, false) });
    const { ran, run } = runner();
    const view = render(<Changes repo="r" run={run} status={{ ...clean, modified: ["m"] }} />);
    await click("Changes in m");
    expect(await screen.findByText("No differences.")).toBeInTheDocument();
    await click("apply stash s1");
    await click("pop stash s2");
    await click("drop stash s2");
    await click("Stash changes");
    await type("Stash note", "wip");
    await userEvent.click(screen.getByLabelText("Include new files"));
    await click("Stash changes");
    await waitFor(() => expect(screen.getByLabelText("Stash note")).toHaveValue(""));
    stashes = envelope(null);
    view.rerender(<Changes repo="r" run={run} status={{ ...clean }} />);
    await waitFor(() => expect(screen.queryByRole("button", { name: "apply stash s1" })).toBeNull());
    expect(ran).toEqual(["stash apply s1", "stash pop s2", "stash drop s2", "stash push", "stash push --message=wip --include-untracked"]);
  });

  it("keeps the stash note when stashing fails", async () => {
    fakeAv();
    const { run } = runner(no);
    render(<Changes repo="r" run={run} status={clean} />);
    await type("Stash note", "wip");
    await click("Stash changes");
    expect(screen.getByLabelText("Stash note")).toHaveValue("wip");
  });
});

describe("history", () => {
  const commits = [{ hash: "h1", short: "h1", message: "one", timestamp: "2026-12-01T10:00:00", tags: [], metrics: {} }];

  it("undoes, resets and finds earlier positions again", async () => {
    let entries: unknown = envelope({ entries: [{ old: null, new: "0123456789", action: "commit: one", time: "2026-12-01T10:00:00" }] });
    fakeAv({ reflog: () => entries as typeof ok });
    const { ran, run } = runner();
    render(<History repo="r" run={run} commits={commits} more={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Undo the selected commit" })).toBeDisabled();
    await userEvent.click(screen.getByLabelText("Select h1"));
    await click("Undo the selected commit");
    await userEvent.selectOptions(screen.getByLabelText("Reset mode"), "--hard");
    expect(screen.getByText(/Uncommitted work is lost/)).toBeInTheDocument();
    await click("Move the branch to the selected commit");
    await click("Show earlier positions");
    await click("Go back to 01234567");
    await type("Tag name", "best");
    await type("Tag message", "why");
    await click("Tag the selected commit");
    entries = envelope({ entries: [] });
    await click("Show earlier positions");
    expect(await screen.findByText("Nothing recorded yet.")).toBeInTheDocument();
    entries = envelope(null);
    await click("Show earlier positions");
    expect(ran).toEqual(["revert h1", "reset h1 --hard", "reset 0123456789 --hard", "tag create best h1 --message=why"]);
  });
});

describe("branches and sync", () => {
  it("merges with a message and conflict markers", async () => {
    const { ran, run } = runner();
    render(<Branches run={run as never} branches={[{ name: "exp", current: false }]} tags={[]} dirty={false} />);
    await type("Merge message", "bring it in");
    await userEvent.click(screen.getByLabelText("Write conflict markers into text files"));
    await click("Merge exp");
    expect(ran).toEqual(["merge exp --message=bring it in --markers"]);
  });

  it("syncs with the chosen remote and pushes tags", async () => {
    const { ran, run } = runner();
    render(<Sync run={run as never} remotes={[{ name: "origin", url: "u" }, { name: "lab", url: "v" }]} queued={0} />);
    await userEvent.selectOptions(screen.getByLabelText("Sync with"), "lab");
    for (const name of ["Push", "Pull", "Fetch", "Push tags"]) await click(name);
    expect(ran).toEqual(["push --remote=lab", "pull --remote=lab", "fetch --all --remote=lab", "push --tags --remote=lab"]);
  });
});

describe("maintenance", () => {
  it("previews a repair before making it, and saves only changed settings", async () => {
    let saves = true;
    fakeAv({
      doctor: envelope({ checks: [{ level: "ok", message: "healthy" }] }),
      "doctor --fix --dry-run": envelope({ actions: ["remove stale lock"] }),
      config: envelope({ project_name: "old", author: null, remote_url: "http://a", compression: "off" }),
    });
    const ran: string[] = [];
    const run = vi.fn(async (argv: string[]) => {
      ran.push(argv.join(" "));
      return { ok: saves, data: {}, error: null, code: saves ? 0 : 1 };
    });
    render(<Maintenance repo="r" run={run} />);
    await click("Health check");
    expect(await screen.findByText(/healthy/)).toBeInTheDocument();
    await click("Fix what is safe…");
    await click("Leave it");
    expect(screen.queryByLabelText("Proposed repairs")).toBeNull();
    await click("Fix what is safe…");
    await click("Repair now");

    const name = screen.getByLabelText("Project name");
    await waitFor(() => expect(name).toHaveValue("old"));
    expect(screen.getByRole("button", { name: "Save settings" })).toBeDisabled();
    await userEvent.type(name, "er");
    await type("Author of commits", "me");
    await userEvent.clear(screen.getByLabelText("Registry address"));
    await userEvent.selectOptions(screen.getByLabelText(/Compress large files/), "on");
    saves = false;
    await click("Save settings");
    saves = true;
    await click("Save settings");
    expect(ran).toEqual(["doctor --fix", "config --name=older --author=me --compression=on", "config --name=older --author=me --compression=on"]);
  });

  it("shows an empty form when the settings cannot be read", async () => {
    const calls = fakeAv({ config: envelope(null, false) });
    render(<Maintenance repo="r" run={runner().run} />);
    await waitFor(() => expect(calls).toContain("config"));
    expect(screen.getByLabelText("Project name")).toHaveValue("");
  });
});
