import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CommandsPage from "../commands/page";
import RepositoryPage from "@/areas/vault/RepoScreen";
import { EditionGate } from "@/components/EditionGate";
import { InstallPanel } from "@/components/InstallPanel";
import { DiffView, bytes } from "@/areas/vault/Diff";
import { MainUpgrade } from "@/components/MainUpgrade";
import { Page } from "@/components/Page";
import { detectEdition } from "@/lib/edition";
import { browser, desktop, envelope } from "../../components/__tests__/helpers";

vi.mock("next/navigation", () => ({ useSearchParams: () => ({ get: () => null }), useRouter: () => ({ push: vi.fn() }) }));

const click = (name: string | RegExp) => userEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, text: string) => userEvent.type(screen.getByLabelText(label), text);
const assign = vi.fn();
const replace = vi.fn();
const reload = vi.fn();

beforeEach(() => {
  window.localStorage.clear();
  browser();
  assign.mockReset();
  replace.mockReset();
  reload.mockReset();
  Object.defineProperty(window, "location", {
    configurable: true,
    value: { pathname: "/", search: "", href: "http://localhost/", assign, replace, reload },
  });
});
afterEach(() => vi.restoreAllMocks());

const commit = (n: number, extra = {}) => ({
  hash: `hash${n}`,
  short: `h${n}`,
  message: `commit ${n}`,
  timestamp: "2026-12-19T10:00:00+00:00",
  tags: [],
  metrics: { val_loss: n },
  decorations: [],
  ...extra,
});

const comparison = {
  artifacts: [
    { path: "m.safetensors", status: "modified", size_before: 2_000_000, size_after: 3_000_000_000, stored_new_bytes: 1500,
      reused_pct: 0.9, tensors: { changed: [{ name: "w" }], added: [], removed: [] } },
    { path: "b.txt", status: "renamed", renamed_from: "a.txt", size_before: 3, size_after: 3, stored_new_bytes: 0,
      reused_pct: 1, text_diff: "+line" },
    { path: "c.bin", status: "modified", size_before: 4, size_after: 4, stored_new_bytes: 4, reused_pct: 0,
      first_difference: 2 },
  ],
};

type Reply = ReturnType<typeof envelope> | { error: string } | { cancelled: boolean };

/** A repository made of canned answers; every argv that was run is kept in `ran`. */
function fakeAv(overrides: Record<string, Reply | ((argv: string[]) => Reply)> = {}) {
  const ran: string[] = [];
  const base: Record<string, Reply> = {
    edition: envelope({ edition: "lite" }),
    status: envelope({ branch: "main", staged: ["s.txt"], removed: ["gone.txt"], modified: ["m.txt"], untracked: ["u.txt"],
      deleted: ["d.txt"], queued: 2 }),
    log: envelope({ commits: [commit(2, { decorations: ["main"] }), commit(1, { tags: ["best"] })] }),
    branch: envelope({ branches: [{ name: "main", current: true }, { name: "exp", current: false }] }),
    "tag list": envelope({ tags: [{ name: "best" }] }),
    "remote list": envelope({ remotes: [{ name: "origin", url: "https://a.example" }, { name: "lab", url: "https://b.example" }] }),
  };
  desktop({
    "plugin:dialog|open": "C:/picked",
    av_run: (args: Record<string, unknown>) => {
      const argv = args.argv as string[];
      const line = argv.join(" ");
      ran.push(line);
      const key = Object.keys(overrides).find((k) => line === k || line.startsWith(`${k} `));
      if (key) {
        const found = overrides[key];
        return typeof found === "function" ? found(argv) : found;
      }
      return base[line] ?? base[argv.slice(0, 2).join(" ")] ?? base[argv[0]] ?? envelope({ done: line });
    },
  });
  return ran;
}

async function openRepo() {
  render(<RepositoryPage />);
  await type("Repository folder", "C:/repo{Enter}");
  await screen.findByRole("region", { name: "Changes" });
}

const view = (name: string) => userEvent.click(screen.getByRole("tab", { name }));

describe("repository screen", () => {
  it("is part of the desktop app", () => {
    render(<RepositoryPage />);
    expect(screen.getByText("The repository screen is part of the desktop app")).toBeInTheDocument();
  });

  it("opens a folder, remembers ten and reopens the last one", async () => {
    window.localStorage.setItem("av.recentRepos", JSON.stringify(Array.from({ length: 10 }, (_, i) => `C:/r${i}`)));
    fakeAv();
    render(<RepositoryPage />);
    expect(screen.getByText("Open a folder")).toBeInTheDocument();
    await click("Open");
    expect(screen.getByText("Open a folder")).toBeInTheDocument();
    await click("Browse…");
    await screen.findByRole("region", { name: "Changes" });
    expect(JSON.parse(window.localStorage.getItem("av.recentRepos")!)).toHaveLength(10);
    expect(window.localStorage.getItem("av.repo")).toBe("C:/picked");
    await click("C:/r3");
    await waitFor(() => expect(window.localStorage.getItem("av.repo")).toBe("C:/r3"));
  });

  it("survives a broken list of recent folders and a closed folder dialog", async () => {
    window.localStorage.setItem("av.recentRepos", "{broken");
    window.localStorage.setItem("av.repo", "C:/last");
    fakeAv();
    render(<RepositoryPage />);
    await screen.findByRole("region", { name: "Changes" });
    desktop({ "plugin:dialog|open": null });
    await click("Browse…");
    expect(screen.getByLabelText("Repository folder")).toHaveValue("C:/last");
  });

  it("offers to initialize a folder without a repository, and shows other failures", async () => {
    const notARepo = { ...envelope(null, false, { code: "not_a_repo", message: "no repo" }), code: 10 };
    const ran = fakeAv({ status: notARepo });
    render(<RepositoryPage />);
    await type("Repository folder", "C:/new{Enter}");
    await click(await screen.findByRole("button", { name: "Initialize repository here" }).then((b) => b.textContent!));
    await waitFor(() => expect(ran).toContain("init --mode=local --yes --no-repl"));
    fakeAv({ status: { error: "av_not_found" } });
    await click("Open");
    expect(await screen.findByLabelText("Install av")).toBeInTheDocument();
  });

  it("stages, previews and commits with metrics", async () => {
    const ran = fakeAv({ "diff --staged": envelope(comparison) });
    await openRepo();
    for (const name of ["Unstage s.txt", "Unstage gone.txt", "Add m.txt", "Add u.txt", "Remove d.txt", "Add all"]) await click(name);
    expect(ran).toEqual(expect.arrayContaining(["unstage -- s.txt", "add -- m.txt", "add -- u.txt", "rm -- d.txt", "add ."]));
    await click("Preview what will be committed");
    const table = await screen.findByLabelText("Comparison");
    expect(within(table).getByText("a.txt → b.txt")).toBeInTheDocument();
    expect(within(table).getByText("m.safetensors: changed tensors w")).toBeInTheDocument();
    expect(within(table).getByText("c.bin: first differing byte 2")).toBeInTheDocument();
    await type("Commit message", "epoch 1");
    await type("Metric name 1", "val_loss");
    await type("Metric value 1", "0.3");
    await click("Add metric");
    await type("Metric name 2", "ignored");
    await click("Commit");
    await waitFor(() => expect(ran).toContain("commit --message=epoch 1 --metric val_loss=0.3"));
    await waitFor(() => expect(screen.getByLabelText("Commit message")).toHaveValue(""));
  });

  it("keeps the message when a commit fails and says when nothing changed", async () => {
    fakeAv({
      status: envelope({ branch: "main", staged: ["a"], removed: [], modified: [], untracked: [], deleted: [], queued: 0 }),
      commit: envelope(null, false, { code: "validation", message: "bad" }),
    });
    await openRepo();
    await type("Commit message", "m");
    await click("Commit");
    expect(await screen.findByText(/validation: bad/)).toBeInTheDocument();
    expect(screen.getByLabelText("Commit message")).toHaveValue("m");
    fakeAv({ status: envelope({ branch: "main", staged: [], removed: [], modified: [], untracked: [], deleted: [], queued: 0 }),
      log: envelope(null, false), branch: envelope(null, false), "tag list": envelope(null, false), "remote list": envelope(null, false) });
    await click("Open");
    expect(await screen.findByText("Nothing changed since the last commit.")).toBeInTheDocument();
    expect(screen.getByText("No commits yet.")).toBeInTheDocument();
    expect(screen.getByText("No remote yet: everything stays on this computer.")).toBeInTheDocument();
  });

  it("shows, compares, tags and restores from history, and loads older commits", async () => {
    const many = Array.from({ length: 20 }, (_, i) => commit(20 - i));
    const ran = fakeAv({ log: envelope({ commits: many }), show: envelope({ message: "shown commit" }),
      "diff hash19 hash20": envelope({ artifacts: [] }) });
    await openRepo();
    await view("History");
    await click("Details of h20");
    expect(await screen.findByText("shown commit")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Select h20"));
    await type("Tag name", "release");
    await click("Tag the selected commit");
    await click("Restore from the selected commit");
    await type("File to restore", "m.bin");
    await click("Restore from the selected commit");
    await userEvent.click(screen.getByLabelText("Discard uncommitted changes"));
    await click("Restore from the selected commit");
    await userEvent.click(screen.getByLabelText("Select h19"));
    await click("Compare the two selected");
    expect(await screen.findByText("No differences.")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("Select h18"));
    expect(screen.getByLabelText("Select h20")).not.toBeChecked();
    await userEvent.click(screen.getByLabelText("Select h18"));
    await click("Show older");
    await waitFor(() => expect(ran).toContain("log --limit=40"));
    expect(ran).toEqual(expect.arrayContaining(["tag create release hash20", "restore --source=hash20 -- .",
      "restore --source=hash20 -- m.bin", "restore --source=hash20 --force -- m.bin", "diff hash19 hash20"]));
  });

  it("switches, creates, deletes and merges branches with a side per conflict", async () => {
    let remaining = ["a.py", "b.py"];
    const ran = fakeAv({
      "merge exp": envelope(null, false, { code: "merge_conflict", message: "conflicts", data: { conflicts: remaining } }),
      "merge --resolve": (argv) => {
        remaining = remaining.filter((p) => p !== argv[2]);
        return envelope({ remaining });
      },
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    await openRepo();
    await view("Branches");
    await click("Switch to exp");
    await click("Delete exp");
    await click("Delete exp");
    expect(confirm).toHaveBeenCalledTimes(2);
    await type("New branch name", "next");
    await click("Create branch");
    await click("Delete tag best");
    await click("Merge exp");
    const panel = await screen.findByLabelText("Merge conflicts");
    expect(within(panel).getByRole("button", { name: "Commit the merge" })).toBeDisabled();
    await click("Keep mine for a.py");
    await click("Take theirs for b.py");
    await click("Commit the merge");
    await waitFor(() => expect(screen.queryByLabelText("Merge conflicts")).not.toBeInTheDocument());
    await click("Merge exp");
    expect(ran).toEqual(expect.arrayContaining(["checkout --force exp", "branch --delete exp", "branch next",
      "tag delete best", "merge --resolve a.py --ours", "merge --resolve b.py --theirs", "merge --continue"]));
  });

  it("switches a clean tree without force, aborts a merge and ignores a failed step", async () => {
    const ran = fakeAv({
      status: envelope({ branch: "main", staged: [], removed: [], modified: [], untracked: [], deleted: [], queued: 0 }),
      "merge exp": envelope(null, false, { code: "merge_conflict", message: "c", data: { conflicts: ["x"] } }),
      "merge --resolve": envelope(null, false, { code: "validation", message: "no" }),
      "merge --abort": envelope({ restored: [] }),
      branch: (argv) => (argv.length > 1 ? envelope(null, false) : envelope({ branches: [{ name: "exp", current: false }] })),
    });
    await openRepo();
    await view("Branches");
    await click("Switch to exp");
    await type("New branch name", "dup");
    await click("Create branch");
    expect(screen.getByLabelText("New branch name")).toHaveValue("dup");
    await click("Merge exp");
    await click("Keep mine for x");
    expect(screen.getByLabelText("Merge conflicts")).toBeInTheDocument();
    await click("Abort the merge");
    await waitFor(() => expect(screen.queryByLabelText("Merge conflicts")).not.toBeInTheDocument());
    expect(ran).toContain("checkout exp");
  });

  it("adds and updates remotes, retries the queue and syncs", async () => {
    const ran = fakeAv({ "remote add bad": envelope(null, false, { code: "validation", message: "taken" }) });
    await openRepo();
    await view("Sync");
    await click("Remove remote lab");
    await type("Remote URL", "https://c.example");
    await click("Save remote");
    await waitFor(() => expect(screen.getByLabelText("Remote URL")).toHaveValue(""));
    await userEvent.clear(screen.getByLabelText("Remote name"));
    await type("Remote name", "bad");
    await type("Remote URL", "http://d.example");
    await userEvent.click(screen.getByRole("checkbox", { name: /plain http/ }));
    await click("Save remote");
    await userEvent.clear(screen.getByLabelText("Remote name"));
    await type("Remote name", "nas");
    await click("Save remote");
    for (const name of ["Retry now", "Push", "Pull", "Fetch"]) await click(name);
    expect(ran).toEqual(expect.arrayContaining(["remote remove lab", "remote set-url origin https://c.example",
      "remote add nas http://d.example", "remote set-url --allow-insecure-auth nas http://d.example", "push", "pull", "fetch --all"]));
    expect(ran).not.toContain("remote set-url --allow-insecure-auth bad http://d.example");
  });

  it("verifies, shows figures and cleans up only after a preview", async () => {
    const ran = fakeAv({
      fsck: envelope(null, false, { code: "integrity_failed", message: "1 object is corrupt", data: { corrupt: ["abc"] } }),
      stats: envelope({ commits: 2 }),
      "gc --local --dry-run": envelope({ objects_removed: 3, temp_files_removed: 1, bytes_freed: 2048 }),
    });
    await openRepo();
    await view("Maintenance");
    await click("Verify repository");
    expect(await screen.findByText(/1 object is corrupt/)).toBeInTheDocument();
    await click("Storage figures");
    await click("Clean up…");
    expect(await screen.findByText(/would remove 3 unused/)).toHaveTextContent("2.0 kB");
    await click("Clean up now");
    await waitFor(() => expect(screen.queryByText(/would remove/)).not.toBeInTheDocument());
    expect(ran).toContain("gc --local");
  });
});

describe("legal hold", () => {
  it("shows, sets and releases a hold for the folder's project", async () => {
    window.localStorage.setItem("av.edition", "main");
    const ran = fakeAv({
      config: envelope({ project_name: "vision" }),
      "hold show": envelope({ history: [] }),
      "hold set": envelope({ project_id: "p" }),
      "hold release": envelope(null, false),
    });
    await openRepo();
    await view("Maintenance");
    await click("Show holds");
    expect(screen.getByRole("button", { name: "Hold" })).toBeDisabled();
    await userEvent.setup().type(screen.getByLabelText("Reason"), "a case");
    await click("Hold");
    await click("Release");
    await waitFor(() => expect(ran).toContain("hold release vision --reason a case"));
    expect(ran).toEqual(expect.arrayContaining(["hold show vision", "hold set vision --reason a case"]));
  });
});

describe("editions", () => {
  it("asks av which edition it is and remembers it", async () => {
    fakeAv();
    expect(await detectEdition()).toBe("lite");
    expect(window.localStorage.getItem("av.edition")).toBe("lite");
    fakeAv({ edition: envelope(null, false) });
    expect(await detectEdition()).toBeNull();
    fakeAv({ edition: envelope({ edition: "other" }) });
    expect(await detectEdition()).toBeNull();
  });

  it("leads AV Lite from the connect screen to the overview, and leaves AV Main and browsers alone", async () => {
    render(<EditionGate />); // a browser: nothing to ask
    const ran = fakeAv();
    window.location.pathname = "/connect";
    render(<EditionGate />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    replace.mockReset();
    window.location.pathname = "/account";
    render(<EditionGate />);
    await waitFor(() => expect(ran).toHaveLength(2));
    await new Promise((resolve) => setTimeout(resolve, 0));
    fakeAv({ edition: envelope({ edition: "main" }) });
    window.location.pathname = "/connect";
    render(<EditionGate />);
    await waitFor(() => expect(window.localStorage.getItem("av.edition")).toBe("main"));
    expect(replace).not.toHaveBeenCalled();
    expect(ran.length).toBeGreaterThan(0);
    // The screen was drawn for the other edition, so it is loaded again.
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    fakeAv();
    window.location.pathname = "/account";
    render(<EditionGate />);
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(2));
  });

  it("hides AV Main screens and commands in AV Lite", async () => {
    fakeAv();
    window.localStorage.setItem("av.edition", "lite");
    const page = render(<Page title="T">x</Page>);
    expect(screen.queryByRole("link", { name: "Runs" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Repository" })).toBeInTheDocument();
    page.unmount();
    render(<CommandsPage />);
    expect(screen.queryByRole("tab", { name: "Policies" })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Work" })).toBeInTheDocument();
    await type("Search commands", "sweep");
    expect(screen.queryByRole("button", { name: /^sweep/ })).not.toBeInTheDocument();
  });

  it("installs AV Main only after a yes", async () => {
    const answers: Reply[] = [{ cancelled: true }, envelope(null, false, { code: "validation", message: "pip failed" }), envelope({})];
    const ran = fakeAv({ "edition --set": () => answers.shift()! });
    vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    render(<MainUpgrade />);
    await click("AV Main");
    await click("Install AV Main");
    expect(ran).toEqual([]);
    await click("Install AV Main");
    await click("Install AV Main");
    expect(await screen.findByText(/pip failed/)).toBeInTheDocument();
    await click("Install AV Main");
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/"));
  });

  it("lists the three editions and the add-ons with copy buttons", async () => {
    const write = vi.fn();
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: write } });
    render(<InstallPanel />);
    expect(screen.getAllByRole("listitem")).toHaveLength(5);
    await click("Copy AV Lite with AV Driver command");
    expect(write).toHaveBeenCalledWith('pip install "aether-vault-lite[driver]"');
    await click("Copy AV Lite command");
    expect(write).toHaveBeenCalledWith("pip install aether-vault-lite");
  });

  it("formats sizes and shows nothing without a comparison", () => {
    expect([bytes(1), bytes(1500), bytes(2_500_000), bytes(3_000_000_000)]).toEqual(["1 B", "1.5 kB", "2.5 MB", "3.0 GB"]);
    const { container } = render(<DiffView data={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("repository screen after outside changes", () => {
  it("reads the folder again on Refresh, on R and on coming back to the window", async () => {
    window.localStorage.setItem("av.onboarded", "1"); // without it there is no top bar yet
    const ran = fakeAv();
    await openRepo();
    const reads = () => ran.filter((line) => line === "status").length;
    for (const again of [() => click("Refresh"), async () => void fireEvent.keyDown(window, { key: "r" }), async () => void fireEvent.focus(window)]) {
      const before = reads();
      await again();
      await waitFor(() => expect(reads()).toBeGreaterThan(before));
    }
  });
});
