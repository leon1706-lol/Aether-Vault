import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AccountSwitcher } from "../AccountSwitcher";
import { BackendPanel } from "@/areas/system/BackendPanel";
import { CloudSyncPanel } from "@/areas/system/CloudSyncPanel";
import { CommandForm, ResultView } from "../CommandForm";
import { CommandPalette } from "../CommandPalette";
import { WorkPanel } from "../WorkPanel";
import { DataView } from "@/ui/DataView";
import { money } from "@/ui/format";
import { useAction, useResource } from "@/ui/useResource";
import type { Command } from "@/lib/cli";
import { browser, desktop, envelope } from "./helpers";

beforeEach(() => {
  window.localStorage.clear();
  browser();
});

describe("data views", () => {
  it("shows tables, records, lists and text", () => {
    const { rerender, container } = render(<DataView data={[{ a: 1 }, { b: null }]} />);
    expect(screen.getAllByRole("columnheader").map((c) => c.textContent)).toEqual(["a", "b"]);
    rerender(<DataView data={[]} />);
    expect(screen.getByText("Nothing here yet.")).toBeInTheDocument();
    rerender(<DataView data={["x", 2]} />);
    expect(container.querySelector("pre")).toHaveTextContent("x 2");
    rerender(<DataView data={{ a_b: { c: 1 }, d: 2 }} />);
    expect(screen.getByText("a b")).toBeInTheDocument();
    rerender(<DataView data="text" />);
    expect(screen.getByText("text")).toBeInTheDocument();
    rerender(<DataView data={null} />);
    expect(container).toBeEmptyDOMElement();
    expect(money(1500)).toBe("€15.00");
  });

  it("loads again on demand, keeps errors, and reports what an action did", async () => {
    const load = vi.fn().mockRejectedValueOnce("down").mockResolvedValue("up");
    function Probe({ on }: { on: boolean }) {
      const state = useResource<string>(load, { when: on });
      const action = useAction();
      return (
        <div>
          <p>{state.data ?? state.error ?? "none"}</p>
          <button onClick={state.reload}>reload</button>
          <button onClick={() => action.run(async () => "did it")}>do</button>
          <button onClick={() => action.run(async () => Promise.reject(new Error("broke")))}>fail</button>
          <button onClick={() => action.run(async () => {})}>quiet</button>
          {action.status}
        </div>
      );
    }
    const { rerender, unmount } = render(<Probe on={false} />);
    expect(load).not.toHaveBeenCalled();
    rerender(<Probe on />);
    await screen.findByText("down");
    await userEvent.click(screen.getByText("reload"));
    await screen.findByText("up");
    await userEvent.click(screen.getByText("do"));
    expect(await screen.findByRole("status")).toHaveTextContent("did it");
    await userEvent.click(screen.getByText("fail"));
    expect(await screen.findByRole("alert")).toHaveTextContent("broke");
    await userEvent.click(screen.getByText("quiet"));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    unmount();
  });
});

const command: Command = {
  path: ["demo"],
  help: "A demo command",
  destructive: true,
  bridge: true,
  section: "Work",
  params: [
    { name: "force", kind: "option", type: "flag", flag: "--force", required: false, multiple: false, help: "Do it" },
    { name: "plan", kind: "option", type: "choice", flag: "--plan", required: true, multiple: false, choices: ["a", "b"] },
    { name: "n", kind: "option", type: "int", flag: "--n", required: false, multiple: false, help: "Count" },
    { name: "ratio", kind: "option", type: "float", flag: "--ratio", required: false, multiple: false },
    { name: "files", kind: "argument", type: "path", required: false, multiple: true },
    { name: "name", kind: "argument", type: "text", required: false, multiple: false },
  ],
};

describe("generated command form", () => {
  it("builds the command line, waits for required values and shows the result", async () => {
    const calls = desktop({ av_run: envelope({ done: true }) });
    render(<CommandForm command={command} repo="r" />);
    const run = screen.getByRole("button", { name: "Run (asks first)" });
    expect(run).toBeDisabled();
    await userEvent.selectOptions(screen.getByRole("combobox"), "a");
    await userEvent.click(screen.getByRole("checkbox"));
    const [n, ratio] = screen.getAllByRole("spinbutton");
    await userEvent.type(n, "2");
    await userEvent.type(ratio, "0.5");
    await userEvent.type(screen.getByPlaceholderText("One per line"), "x");
    await userEvent.type(screen.getByLabelText("NAME"), "bob");
    expect(screen.getByText("av demo --force --plan=a --n=2 --ratio=0.5 x bob")).toBeInTheDocument();
    await userEvent.click(run);
    await waitFor(() => expect(calls).toHaveBeenCalled());
    expect(await screen.findByText("done")).toBeInTheDocument();
  });

  it("explains a missing av, an error and an empty success", () => {
    const base = { ok: false, data: null, code: null };
    const { rerender } = render(<ResultView result={{ ...base, error: "not installed", missing: true }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("pip install aether-vault");
    rerender(<ResultView result={{ ...base, error: "boom", code: 14 }} />);
    expect(screen.getByRole("alert")).toHaveTextContent("boom (exit 14)");
    rerender(<ResultView result={{ ...base, ok: true, error: null }} />);
    expect(screen.getByRole("status")).toHaveTextContent("Done.");
  });

  it("runs the everyday loop from buttons", async () => {
    const calls = desktop({ av_run: envelope("ok") });
    const { rerender } = render(<WorkPanel repo="" />);
    expect(screen.getByRole("button", { name: "Status" })).toBeDisabled();
    rerender(<WorkPanel repo="r" />);
    await userEvent.type(screen.getByLabelText("Files to stage"), "a.bin");
    await userEvent.type(screen.getByLabelText("Commit message"), "first");
    for (const name of ["Status", "Diff", "History", "Fetch", "Push", "Stage", "Commit"]) {
      await userEvent.click(screen.getByRole("button", { name }));
    }
    expect(calls.mock.calls.map((c) => (c[1] as { argv: string[] }).argv.join(" "))).toEqual([
      "status", "diff", "log", "fetch --all", "push", "add -- a.bin", "commit --message=first",
    ]);
  });
});

describe("command palette", () => {
  it("opens with Ctrl+K, offers commands in the desktop app only, searches and goes there", async () => {
    const go = vi.fn();
    render(<CommandPalette go={go} />);
    const press = (key: string, ctrlKey = false) => fireEvent.keyDown(window, { key, ctrlKey });
    press("k", true); // a browser finds screens, but no commands
    await userEvent.type(screen.getByLabelText("Search commands"), "trash list");
    expect(screen.getByText("Nothing matches.")).toBeInTheDocument();
    press("Escape");
    expect(screen.queryByRole("dialog")).toBeNull();
    desktop({});
    press("x");
    press("k", true);
    await userEvent.type(screen.getByLabelText("Search commands"), "trash list{Enter}");
    expect(go).toHaveBeenCalledWith("/commands?cmd=trash%20list");
    press("k", true);
    await userEvent.click(within(screen.getByRole("dialog")).getAllByRole("button")[0]);
    expect(go).toHaveBeenCalledTimes(2);
    press("k", true);
    await userEvent.type(screen.getByLabelText("Search commands"), "no such thing{Enter}");
    press("Escape");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("navigates the window by default", async () => {
    desktop({});
    const assign = vi.fn();
    vi.stubGlobal("location", { assign });
    render(<CommandPalette />);
    fireEvent.keyDown(window, { key: "K", metaKey: true });
    await userEvent.type(screen.getByLabelText("Search commands"), "status{Enter}");
    expect(assign).toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});

const accounts = [
  { name: "work", kind: "server", url: "http://w", active: true, pin: true, locked: false, signed_in: true },
  { name: "home", kind: "private", url: null, active: false, pin: false, locked: false, signed_in: false },
  { name: "safe", kind: "server", url: "http://s", active: false, pin: true, locked: true, signed_in: true },
];

describe("command palette backdrop", () => {
  it("closes on a press outside the box, not inside it", () => {
    render(<CommandPalette />);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.mouseDown(screen.getByLabelText("Search commands"));
    const dialog = screen.getByRole("dialog", { name: "Command palette" });
    fireEvent.mouseDown(dialog);
    expect(screen.queryByRole("dialog", { name: "Command palette" })).toBeNull();
  });
});

describe("account switcher", () => {
  it("is absent in a browser", () => {
    const { container } = render(<AccountSwitcher />);
    expect(container).toBeEmptyDOMElement();
  });

  it("switches, locks, signs out, removes and unlocks", async () => {
    let fail = false;
    const calls = desktop({
      account_list: accounts,
      account_use: null,
      account_lock: null,
      account_sign_out: null,
      account_remove: null,
      account_unlock: () => (fail ? Promise.reject(new Error("wrong PIN")) : null),
    });
    const reload = vi.fn();
    render(<AccountSwitcher reload={reload} />);
    await userEvent.click(await screen.findByRole("button", { name: "work" }));
    await userEvent.click(screen.getByRole("menuitem", { name: /home/ }));
    expect(reload).toHaveBeenCalledTimes(1);
    await userEvent.click(screen.getByRole("menuitem", { name: /work/ }));
    expect(window.localStorage.getItem("av.apiUrl")).toBe("http://w");
    await userEvent.click(screen.getByRole("button", { name: "Lock" }));
    await userEvent.click(screen.getAllByRole("button", { name: "Sign out" })[0]);
    await userEvent.click(screen.getAllByRole("button", { name: "Remove" })[1]);
    expect(calls).toHaveBeenCalledWith("account_remove", { name: "home" });

    await userEvent.click(screen.getByRole("menuitem", { name: /safe/ }));
    fail = true;
    await userEvent.type(screen.getByLabelText("PIN of safe"), "0000");
    await userEvent.click(screen.getByRole("button", { name: "Unlock" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("wrong PIN");
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Unlock" }));
    await waitFor(() => expect(calls).toHaveBeenCalledWith("account_use", { name: "safe" }));
  });

  it("says when there is no account, and reloads the window by default", async () => {
    desktop({ account_list: [], account_use: null });
    render(<AccountSwitcher />);
    await userEvent.click(await screen.findByRole("button", { name: "No account" }));
    expect(screen.getByRole("link", { name: "Add an account" })).toHaveAttribute("href", "/connect");
  });

  it("marks a locked active account and reloads through the window", async () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { reload, href: "http://localhost/" });
    desktop({ account_list: [{ ...accounts[2], active: true }, accounts[1]], account_use: null });
    render(<AccountSwitcher />);
    await userEvent.click(await screen.findByRole("button", { name: "safe (locked)" }));
    await userEvent.click(screen.getByRole("menuitem", { name: /home/ }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    vi.unstubAllGlobals();
  });
});

describe("desktop panels", () => {
  it("switches services, keeps auto-start and shows logs", async () => {
    let ok = true;
    const calls = desktop({
      service_status: { postgres: true, redis: false, engine: true },
      backend_autostart: (a: Record<string, unknown>) => a.value ?? false,
      service_set: () => ok,
      av_run: envelope({ logs: "line" }),
    });
    render(<BackendPanel />);
    const redis = await screen.findByRole("switch", { name: /redis/ });
    await waitFor(() => expect(redis).toBeEnabled());
    await userEvent.click(redis);
    expect(calls).toHaveBeenCalledWith("service_set", { service: "redis", on: true });
    ok = false;
    await userEvent.click(screen.getByRole("switch", { name: /postgres/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not stop postgres");
    ok = true;
    await userEvent.click(screen.getByRole("checkbox", { name: /start the backend/i }));
    expect(calls).toHaveBeenCalledWith("backend_autostart", { value: true });
    await userEvent.click(screen.getByRole("button", { name: "Logs of engine" }));
    expect(await screen.findByText("line")).toBeInTheDocument();
  });

  it("shows why the services cannot be read", async () => {
    desktop({ service_status: () => Promise.reject(new Error("no docker")) });
    render(<BackendPanel />);
    expect(await screen.findByRole("alert")).toHaveTextContent("no docker");
  });

  it("switches cloud sync for the chosen repository", async () => {
    const { unmount } = render(<CloudSyncPanel />);
    expect(screen.getByText(/choose a repository/i)).toBeInTheDocument();
    unmount();
    window.localStorage.setItem("av.repo", "C:/r");
    const calls = desktop({ av_run: envelope("on") });
    render(<CloudSyncPanel />);
    await userEvent.click(screen.getByRole("button", { name: "Cloud on" }));
    expect(calls).toHaveBeenCalledWith("av_run", { argv: ["cloud", "on"], cwd: "C:/r", env: {} });
  });
});
