import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { Sidebar } from "../Sidebar";

const shell = { state: { compact: false, closed: [] }, onChange: () => {} };

vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ alt }: { alt: string }) => <img alt={alt} />,
}));

describe("Sidebar", () => {
  it("lists every tab, marks the active one and reports selections", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Sidebar {...shell} active="commits" onSelect={onSelect} />);
    for (const id of ["dashboard", "vaults", "commits", "branches", "storage", "models", "weight-diff", "runs", "metrics", "lineage", "improver", "regression"]) {
      expect(document.getElementById(`nav-${id}`)).not.toBeNull();
    }
    expect(document.getElementById("nav-commits")).toHaveClass("active");
    expect(document.getElementById("nav-runs")).not.toHaveClass("active");
    await user.click(screen.getByRole("link", { name: "Runs" }));
    expect(onSelect).toHaveBeenCalledWith("runs");
  });

  it("opens the API docs in a new tab", async () => {
    const user = userEvent.setup();
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    render(<Sidebar {...shell} active="dashboard" onSelect={vi.fn()} />);
    await user.click(document.getElementById("nav-docs") as HTMLElement);
    expect(open).toHaveBeenCalledWith("http://localhost:8000/docs", "_blank");
    open.mockRestore();
  });

  it("hands the docs address to the system browser in the desktop app", async () => {
    const user = userEvent.setup();
    const invoke = vi.fn().mockResolvedValue(undefined);
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    window.__TAURI_INTERNALS__ = { invoke };
    window.localStorage.setItem("av.apiUrl", "http://registry.test:9000/");
    try {
      render(<Sidebar {...shell} active="dashboard" onSelect={vi.fn()} />);
      await user.click(document.getElementById("nav-docs") as HTMLElement);
      expect(invoke).toHaveBeenCalledWith("open_external", { url: "http://registry.test:9000/docs" });
      expect(open).not.toHaveBeenCalled();
    } finally {
      delete window.__TAURI_INTERNALS__;
      window.localStorage.removeItem("av.apiUrl");
      open.mockRestore();
    }
  });
});
