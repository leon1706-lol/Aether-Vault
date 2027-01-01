import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DriverPage from "@/areas/system/DriverScreen";
import { situation, type DriverStatus } from "@/areas/system/data";
import { browser, desktop, envelope } from "../../components/__tests__/helpers";

let query: Record<string, string> = {};
vi.mock("next/navigation", () => ({
  useSearchParams: () => ({ get: (k: string) => query[k] ?? null }),
  useRouter: () => ({ push: vi.fn() }),
}));

const status = (extra: Partial<DriverStatus> = {}): DriverStatus => ({
  phase: "active", off: false, modules: ["core", "fs"], running: true, profile: "balanced",
  settings: { "verify.limit": "session" }, limits: { memory_cache_mb: 256, disk_cache_gb: 20, workers: 8, inflight_mb: 128 },
  ...extra,
});

const mount = { id: "m1", path: "/mnt/a", name: "train", mode: "overlay", commit: "abcdef0123456789", open_files: 1,
  writeback_status: { local: 1 } };

const answers: Record<string, unknown> = {};
let ran: string[][] = [];
let failing: string | null = null;
let stateText = "one";

function shell() {
  return desktop({
    driver_state: () => stateText,
    "plugin:dialog|open": "/picked",
    av_run: (args: Record<string, unknown>) => {
      const argv = args.argv as string[];
      ran.push(argv);
      const line = argv.join(" ");
      if (failing && line.startsWith(failing)) return envelope(null, false, { code: "validation", message: "no" });
      const key = Object.keys(answers).sort((a, b) => b.length - a.length).find((k) => line.startsWith(k));
      return envelope(key ? answers[key] : {});
    },
  });
}

beforeEach(() => {
  query = {};
  ran = [];
  failing = null;
  stateText = "one";
  window.localStorage.clear();
  Object.assign(answers, {
    "driver status": status(),
    "driver modules": { modules: [{ name: "core", title: "Core", required: true, enabled: true }, { name: "fs", title: "Filesystem", required: false, enabled: false }] },
    "fs mounts": { mounts: [mount] },
    "quiet status": { mode: "auto", active: false, reasons: [] },
    "fs diff": { added: ["a.txt"], modified: ["b.txt"], removed: ["c.txt"] },
    "fs restore-point list": { points: [{ id: 3, time: 1_800_000_000, reason: "commit" }] },
    "fs provenance": { commit: "abc" },
    "fs why": { reads: [] },
    "driver cache status": { objects: 2, bytes: 1024 ** 3, budget: 2 * 1024 ** 3, quarantined: 0, verify: "session" },
    "driver hardware": { cpu: { name: "CPU", physical: 8 }, ram_gb: 32, gpu: { name: "GPU", vram_gb: 16 } },
    "driver doctor": { checks: [{ name: "installed", ok: true, detail: "yes" }, { name: "adapter", ok: false, detail: "missing", fix: "install it" }] },
    "driver model list": { sessions: [] },
  });
  shell();
});
afterEach(() => vi.restoreAllMocks());

const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const ranLine = (line: string) => expect(ran.map((a) => a.join(" "))).toContain(line);

describe("the four states", () => {
  it("names them from the status", () => {
    expect(situation(status({ phase: "not_installed" }))).toBe("missing");
    expect(situation(status({ phase: "inactive", off: true }))).toBe("off");
    expect(situation(status({ off: true }))).toBe("off");
    expect(situation(status({ running: false }))).toBe("idle");
    expect(situation(status())).toBe("working");
  });

  it("installs when it is not there and asks no runtime for mounts", async () => {
    answers["driver status"] = status({ phase: "not_installed", running: false });
    render(<DriverPage />);
    await click("Install and enable");
    await waitFor(() => ranLine("driver enable fs"));
    expect(ran.map((a) => a.join(" "))).not.toContain("fs mounts");
  });

  it("shows one switch when off and safe mode when set", async () => {
    answers["driver status"] = status({ off: true, running: false, safe_mode: { safe: true, reason: "crashes" } });
    render(<DriverPage />);
    await userEvent.click(await screen.findByRole("switch"));
    await waitFor(() => ranLine("driver on"));
    expect(screen.queryByText("Mounted versions")).toBeNull();
    await click("Leave safe mode");
    ranLine("driver safe-mode leave");
  });

  it("says so in a browser and when the status cannot be read", async () => {
    browser();
    const { unmount } = render(<DriverPage />);
    expect(await screen.findByText("The Driver screen needs the desktop app")).toBeTruthy();
    unmount();
    shell();
    failing = "driver status";
    render(<DriverPage />);
    expect(await screen.findByText(/validation: no/)).toBeTruthy();
  });
});

describe("working", () => {
  it("says which core runs and how many mount indexes are saved", async () => {
    answers["driver status"] = status({ core: { running: "native", why: "built" } });
    answers["driver cache status"] = { bytes: 0, mount_indexes: 1 };
    render(<DriverPage />);
    const line = await screen.findByText(/Core: native \(built\)\./);
    await waitFor(() => expect(line).toHaveTextContent("1 saved mount index."));
  });

  it("asks before switching off while a mount is in use", async () => {
    render(<DriverPage />);
    await userEvent.click(await screen.findByRole("switch"));
    expect(await screen.findByLabelText("In use")).toHaveTextContent("train: 1 open, can hold changes that are not committed, 1 not sent yet");
    await click("Keep it on");
    expect(screen.queryByLabelText("In use")).toBeNull();
    expect(ran.map((a) => a.join(" "))).not.toContain("driver off");
    await userEvent.click(screen.getByRole("switch"));
    await click("Switch off anyway");
    await waitFor(() => ranLine("driver off"));
  });

  it("switches off at once when nothing is in use", async () => {
    answers["fs mounts"] = { mounts: [{ id: "m2", path: "/mnt/b", mode: "read-only" }] };
    render(<DriverPage />);
    await userEvent.click(await screen.findByRole("switch"));
    await waitFor(() => ranLine("driver off"));
  });

  it("offers to free the cache and to uninstall when off", async () => {
    answers["driver status"] = status({ off: true, running: false });
    render(<DriverPage />);
    await click("Also free 1.0 GB of disk space");
    await waitFor(() => ranLine("driver cache clear"));
    await click("Uninstall");
    await waitFor(() => ranLine("driver uninstall"));
  });

  it("changes modules, limits and quiet mode", async () => {
    render(<DriverPage />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "Filesystem" }));
    await waitFor(() => ranLine("driver enable fs"));
    await userEvent.selectOptions(screen.getByLabelText("Profile"), "minimal");
    await userEvent.selectOptions(screen.getByLabelText("Re-check cached data"), "always");
    await userEvent.selectOptions(screen.getByLabelText("Quiet mode"), "on");
    await waitFor(() => ranLine("quiet on"));
    ranLine("driver configure --profile=minimal");
    ranLine("driver configure --set=verify.limit=always --yes");
  });

  it("works with an overlay mount", async () => {
    render(<DriverPage />);
    await click("Details of train");
    expect(await screen.findByText("removed c.txt")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("Commit message"), "fix");
    await userEvent.type(screen.getByLabelText("New branch (optional)"), "work");
    await click("Commit changes");
    await click("Discard 3 changed files");
    await click("Go back to point 3");
    await userEvent.type(screen.getByLabelText("File in this folder"), "a.txt");
    await click("Where did it come from?");
    await click("Why is it slow?");
    await click("Send now");
    await click("Refresh");
    await click("Unmount");
    for (const line of ["fs commit --message=fix --branch=work /mnt/a", "fs discard /mnt/a",
      "fs restore-point restore --point=3 /mnt/a", "fs provenance /mnt/a/a.txt", "fs why /mnt/a/a.txt",
      "fs sync --wait /mnt/a", "fs refresh /mnt/a", "fs unmount /mnt/a"]) ranLine(line);
    await click("Details of train");
    expect(screen.queryByLabelText("Mount details")).toBeNull();
  });

  it("commits a registry mount into a chosen folder", async () => {
    answers["fs mounts"] = { mounts: [{ ...mount, repo: "http://registry/demo" }] };
    render(<DriverPage />);
    await click("Details of train");
    await userEvent.type(await screen.findByLabelText("Commit message"), "fix");
    await userEvent.type(screen.getByLabelText("Folder that keeps the commit (a clone of the project, or empty)"), "/kept");
    await click("Commit changes");
    await waitFor(() => ranLine("fs commit --message=fix --into=/kept /mnt/a"));
  });

  it("mounts a version and shows why it failed", async () => {
    answers["fs mounts"] = { mounts: [] };
    query = { repo: "/r", ref: "v1" };
    render(<DriverPage />);
    await userEvent.type(await screen.findByLabelText("Empty folder to mount at"), "/m");
    await userEvent.type(screen.getByLabelText("Name (optional)"), "n");
    await click("Mount");
    await waitFor(() => ranLine("fs mount --repo=/r --ref=v1 --mode=read-only --guarantee=on-demand --name=n /m"));
    await click("Choose repository");
    await click("Choose folder");
    failing = "fs mount";
    await click("Mount");
    expect(await screen.findByText("validation: no")).toBeTruthy();
  });

  it("takes every field typed by hand", async () => {
    answers["fs mounts"] = { mounts: [] };
    render(<DriverPage />);
    await userEvent.type(await screen.findByLabelText("Repository folder"), "/r");
    const version = screen.getByLabelText("Version (branch, tag or commit)");
    await userEvent.clear(version);
    await userEvent.type(version, "dev");
    await userEvent.selectOptions(screen.getByLabelText("Mode"), "overlay");
    await userEvent.selectOptions(screen.getByLabelText("When data is missing"), "complete");
    await userEvent.type(screen.getByLabelText("Empty folder to mount at"), "/m");
    await click("Mount");
    await waitFor(() => ranLine("fs mount --repo=/r --ref=dev --mode=overlay --guarantee=complete /m"));
    await userEvent.type(screen.getByLabelText("Differences (A..B, optional)"), "a..b");
    expect(screen.getByLabelText("Mode")).toBeDisabled();
  });

  it("mounts differences", async () => {
    query = { repo: "/r", diff: "a..b" };
    render(<DriverPage />);
    await userEvent.type(await screen.findByLabelText("Empty folder to mount at"), "/m");
    await click("Mount");
    await waitFor(() => ranLine("fs mount --repo=/r --diff=a..b --guarantee=on-demand /m"));
  });

  it("mounts the other ways of showing data", async () => {
    answers["fs mounts"] = { mounts: [] };
    render(<DriverPage />);
    await userEvent.type(await screen.findByLabelText("Repository folder"), "/r");
    await userEvent.type(screen.getByLabelText("Empty folder to mount at"), "/m");
    await userEvent.click(screen.getByLabelText("All branches, tags and commits"));
    await userEvent.click(screen.getByLabelText("Show .zip and .tar files as folders"));
    await userEvent.type(screen.getByLabelText("Label (key=value)"), "team=vision");
    await click("Mount");
    await waitFor(() => ranLine("fs mount --repo=/r --all-versions --guarantee=on-demand --label=team=vision --archives /m"));
    await userEvent.click(screen.getByLabelText("All branches, tags and commits"));
    await userEvent.type(screen.getByLabelText("Save finished checkpoints to branch"), "run-7");
    await userEvent.selectOptions(screen.getByLabelText("Folder layout of an app"), "ollama");
    await userEvent.type(screen.getByLabelText("Model name in the app"), "llm");
    await userEvent.type(screen.getByLabelText("Workload"), "train");
    await click("Mount");
    await waitFor(() => ranLine("fs mount --repo=/r --checkpoints=run-7 --guarantee=on-demand --layout=ollama --layout-name=llm "
      + "--workload=train --label=team=vision --archives /m"));
    await userEvent.type(screen.getByLabelText("Data outside a repository (s3://, https://, folder)"), "s3://b/p");
    expect(screen.getByLabelText("Repository folder")).toBeDisabled();
    await click("Mount");
    await waitFor(() => expect(ran.map((a) => a.join(" ")).some((l) => l.startsWith("fs mount --source=s3://b/p --mode=read-only"))).toBe(true));
  });

  it("saves a receipt of a mount", async () => {
    render(<DriverPage />);
    await click("Details of train");
    await userEvent.type(screen.getByLabelText("Receipt file"), "/proof.json");
    await click("Save proof of what was read");
    await waitFor(() => ranLine("fs receipt --output-file=/proof.json /mnt/a"));
    expect(await screen.findByText("Receipt written to /proof.json.")).toBeTruthy();
  });

  it("shows cache, hardware, health and the other views", async () => {
    render(<DriverPage />);
    await click("Show cache use");
    expect(await screen.findByText(/2 objects, 1.0 GB of 2.0 GB/)).toBeTruthy();
    await click("Clear the cache");
    await click("Show hardware");
    expect(await screen.findByText(/GPU, 16 GB/)).toBeTruthy();
    await click("Tune for this PC");
    await click("Run the doctor");
    expect(await screen.findByText(/adapter: missing — install it/)).toBeTruthy();
    for (const [button, action] of [["Show learned loading", "status"], ["Learn", "on"], ["Stop learning", "off"], ["Forget what was learned", "clear"]]) {
      await click(button);
      await waitFor(() => ranLine(`driver learn ${action}`));
    }
    expect(await screen.findByLabelText("Learned loading", { selector: "pre" })).toHaveTextContent("{}");
    for (const [button, line] of [["Workloads", "driver workload list"], ["Kernel module", "driver kernel status"], ["Log", "driver logs"]]) {
      await click(button);
      await waitFor(() => ranLine(line));
      expect(await screen.findByLabelText(button, { selector: "pre" })).toHaveTextContent("{}");
    }
  });

  it("reloads only when the state file changes while visible", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<DriverPage />);
    await screen.findByText("Mounted versions");
    const count = () => ran.filter((a) => a.join(" ") === "driver status").length;
    await act(() => vi.advanceTimersByTimeAsync(11000));
    expect(count()).toBe(1);
    stateText = "two";
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() => expect(count()).toBe(2));
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    stateText = "three";
    await act(() => vi.advanceTimersByTimeAsync(11000));
    expect(count()).toBe(2);
    vi.useRealTimers();
  });
});
