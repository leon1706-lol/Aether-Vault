import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BranchesPanel } from "@/areas/vault/BranchesPanel";
import { CommitsPanel } from "@/areas/vault/CommitsPanel";
import { RegressionPanel } from "@/areas/evaluation/RegressionPanel";
import { RunsPanel } from "@/areas/runs/RunsPanel";
import type { Commit } from "@/areas/vault/data";
import { browser, registry } from "./helpers";
import { openVault } from "./fakeAv";

const commit: Commit = {
  hash: "a".repeat(64), message: "first", author: "ann", timestamp: "2026-12-01T10:00:00", parent_hash: null,
  root_tree_hash: null, tags: [], metrics: { loss: 0.5 }, project_id: "p1", project_name: "vision", tree: {},
};

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  browser();
  vi.unstubAllGlobals();
});

describe("tables and their detail panels", () => {
  it("opens and closes a branch from the keyboard and the panel", async () => {
    render(<BranchesPanel refs={{ main: "b" }} commits={[{ ...commit, hash: "b", parent_hash: commit.hash, timestamp: null }, commit]} loading={false} projectId={null} error={null} />);
    const row = screen.getByRole("button", { name: /main/ });
    fireEvent.keyDown(row, { key: "Enter" });
    expect(row).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(row, { key: "Enter" });
    expect(row).toHaveAttribute("aria-expanded", "false");
    fireEvent.keyDown(row, { key: "Enter" });
    await userEvent.click(screen.getByRole("button", { name: "Close details" }));
    expect(row).toHaveAttribute("aria-expanded", "false");
  });

  it("opens a version from the keyboard, with its metrics, and closes it", async () => {
    registry({ "GET /api/commits": { commits: [commit], total: 1 }, [`GET /api/commits/${commit.hash}`]: commit });
    render(<CommitsPanel refs={{ main: commit.hash }} />);
    await screen.findByText("first");
    fireEvent.keyDown(screen.getByRole("button", { name: /first/ }), { key: "Enter" });
    expect(await screen.findByText("loss 0.5")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Close details" }));
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it("sorts runs by every column and ticks them for comparison", async () => {
    const run = (id: string, extra = {}) => ({
      id, project_id: "p1", name: null, status: "completed", parent_run_id: null, created_by: null,
      metrics_summary: { loss: 1 }, created_at: "2026-12-01T10:00:00", completed_at: null, ...extra,
    });
    registry({
      "GET /api/runs": { runs: [run("11111111-a"), run("22222222-b", { name: "n", created_by: "bob", project_id: null, created_at: null, status: "odd" })] },
      "GET /api/events": { events: [] },
    });
    openVault();
    render(<RunsPanel projectId="p1" />);
    await screen.findByTestId("run-row-11111111");
    for (const name of ["Compare", "Status", "Run", "Name", "By", "Created", "Metrics", "Project"]) {
      await userEvent.click(screen.getByRole("button", { name }));
    }
    await userEvent.click(screen.getByLabelText("Select run 11111111"));
    expect(screen.getByLabelText("Select run 11111111")).toBeChecked();
    expect(screen.queryByRole("complementary")).toBeNull();
    await userEvent.click(screen.getByLabelText("Select run 11111111"));
    expect(screen.getByLabelText("Select run 11111111")).not.toBeChecked();
  });

  it("reads the safety picture again after a safety action", async () => {
    const fetchMock = registry({ "GET /api/change-sets": { change_sets: [] }, "GET /api/events": { events: [] }, "GET /api/canary-results": { canary_results: [] } });
    openVault();
    render(<RegressionPanel projectId="p1" />);
    await userEvent.click(await screen.findByRole("button", { name: "Unfreeze" }));
    const asked = () => fetchMock.mock.calls.filter(([url]) => String(url).includes("/api/change-sets")).length;
    await waitFor(() => expect(asked()).toBe(2));
  });
});
