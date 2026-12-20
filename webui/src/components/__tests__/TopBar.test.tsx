import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { TopBar } from "../TopBar";

describe("TopBar", () => {
  it("defaults the title to Overview when no title prop is passed", () => {
    render(<TopBar health={null} loading={false} onRefresh={vi.fn()} />);
    expect(screen.getByText("Overview")).toBeInTheDocument();
  });

  it("renders whichever title is passed, locking in the per-tab title fix", () => {
    render(<TopBar health={null} loading={false} onRefresh={vi.fn()} title="Commits" />);
    expect(screen.getByText("Commits")).toBeInTheDocument();
    expect(screen.queryByText("Overview")).not.toBeInTheDocument();
  });

  it("shows the project badge only when a projectName is provided", () => {
    const { rerender } = render(<TopBar health={null} loading={false} onRefresh={vi.fn()} />);
    expect(screen.queryByText(/my-project/)).not.toBeInTheDocument();

    rerender(<TopBar health={null} loading={false} onRefresh={vi.fn()} projectName="my-project" />);
    expect(screen.getByText(/my-project/)).toBeInTheDocument();
  });

  it("shows Server Offline when health is null and not loading", () => {
    render(<TopBar health={null} loading={false} onRefresh={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Server Offline: connection details" })).toHaveTextContent("Offline");
  });

  it("says Online in one word and reveals the address and version on click", () => {
    render(
      <TopBar health={{ status: "ok", version: "1.4.0" }} loading={false} onRefresh={vi.fn()} />
    );
    const button = screen.getByRole("button", { name: "Server Online: connection details" });
    expect(screen.queryByText("http://localhost:8000")).toBeNull();
    fireEvent.click(button);
    expect(screen.getByText("Server Online · v1.4.0")).toBeInTheDocument();
    expect(screen.getByText("http://localhost:8000")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Change or test the connection" })).toHaveAttribute("href", "/connect");

    const panel = () => screen.queryByRole("group", { name: "Connection details" });
    fireEvent.keyDown(document, { key: "a" });
    fireEvent.mouseDown(screen.getByText("Server Online · v1.4.0"));
    expect(panel()).not.toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(panel()).toBeNull();
    fireEvent.click(button);
    fireEvent.mouseDown(document.body);
    expect(panel()).toBeNull();
  });
});

describe("TopBar in the desktop app", () => {
  const props = { health: null, loading: false, onRefresh: () => {} };

  it("offers the account switcher there and a plain link in a browser", () => {
    const { unmount } = render(<TopBar {...props} />);
    expect(screen.getByRole("link", { name: "Account" })).toHaveAttribute("href", "/account");
    unmount();
    window.__TAURI_INTERNALS__ = { invoke: async () => [] };
    render(<TopBar {...props} />);
    expect(screen.queryByRole("link", { name: "Account" })).toBeNull();
    delete window.__TAURI_INTERNALS__;
  });

  it("shows no server status in AV Lite", () => {
    window.__TAURI_INTERNALS__ = { invoke: async () => [] };
    window.localStorage.setItem("av.edition", "lite");
    render(<TopBar {...props} />);
    expect(screen.queryByRole("button", { name: /connection details/ })).toBeNull();
    window.localStorage.removeItem("av.edition");
    delete window.__TAURI_INTERNALS__;
  });

  it("names the group, the screen and the chosen registry project, and reports the buttons", () => {
    const clear = vi.fn();
    const search = vi.fn();
    const menu = vi.fn();
    render(<TopBar {...props} active="runs" title="Runs" projectName="vision" onClearProject={clear} onSearch={search} onMenu={menu} />);
    expect(screen.getByText("Experiments")).toBeInTheDocument();
    screen.getByRole("button", { name: "Clear project filter" }).click();
    screen.getByRole("button", { name: "Search screens and commands" }).click();
    screen.getByRole("button", { name: "Open navigation" }).click();
    expect([clear, search, menu].map((f) => f.mock.calls.length)).toEqual([1, 1, 1]);
  });
});
