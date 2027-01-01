import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import * as api from "@/areas/vault/data";

import { BranchesPanel } from "@/areas/vault/BranchesPanel";
import type { Commit } from "@/areas/vault/data";

function makeCommit(overrides: Partial<Commit> = {}): Commit {
  return {
    hash: "a".repeat(64),
    message: "first commit",
    author: "tester",
    timestamp: "2026-06-26T00:00:00Z",
    parent_hash: null,
    root_tree_hash: "b".repeat(64),
    tags: [],
    metrics: {},
    ...overrides,
  };
}

describe("BranchesPanel", () => {
  it("shows a loading state when there are no refs yet", () => {
    render(<BranchesPanel refs={{}} commits={[]} loading={true} />);
    expect(screen.getByText("Loading branches…")).toBeInTheDocument();
  });

  it("shows an empty state when loading is done and there are no branches", () => {
    render(<BranchesPanel refs={{}} commits={[]} loading={false} />);
    expect(screen.getByText("No branches found")).toBeInTheDocument();
  });

  it("computes an ahead-of-main count for a feature branch sharing the same loaded history", () => {
    const mainTip = makeCommit({ hash: "a".repeat(64), parent_hash: null });
    const featureC2 = makeCommit({ hash: "c".repeat(64), parent_hash: mainTip.hash });
    const featureC3 = makeCommit({ hash: "d".repeat(64), parent_hash: featureC2.hash });

    render(
      <BranchesPanel
        refs={{ "proj/main": mainTip.hash, "proj/feature": featureC3.hash }}
        commits={[featureC3, featureC2, mainTip]}
        loading={false}
      />
    );

    expect(screen.getByText(/2 ahead of proj\/main/)).toBeInTheDocument();
  });

  it("expanding a branch row lists its reachable commits", async () => {
    const user = userEvent.setup();
    const tip = makeCommit({ hash: "a".repeat(64), message: "only commit on main" });

    render(<BranchesPanel refs={{ main: tip.hash }} commits={[tip]} loading={false} />);
    await user.click(screen.getByText("main"));

    // The tip's message already appears once as a preview under the branch header — expanding
    // shows it again inside the reachable-commits list, so two matches is the expected outcome.
    expect(screen.getAllByText("only commit on main")).toHaveLength(2);
  });

  it("notes that branch delete is not available", () => {
    const tip = makeCommit();
    render(<BranchesPanel refs={{ main: tip.hash }} commits={[tip]} loading={false} />);
    expect(screen.getByText(/Branch delete isn't available yet/)).toBeInTheDocument();
  });

  it("shows an error state instead of the empty state when a fetch failed", () => {
    render(<BranchesPanel refs={{}} commits={[]} loading={false} error="401 Unauthorized" />);
    expect(screen.getByText("⚠ 401 Unauthorized")).toBeInTheDocument();
    expect(screen.queryByText("No branches found")).not.toBeInTheDocument();
  });

  it("prefers real data over an error when both are present", () => {
    const tip = makeCommit();
    render(
      <BranchesPanel refs={{ main: tip.hash }} commits={[tip]} loading={false} error="stale error" />
    );
    expect(screen.getByText("main")).toBeInTheDocument();
    expect(screen.queryByText("⚠ stale error")).not.toBeInTheDocument();
  });
  describe("creating a branch from a tip", () => {
    function setup(projectId?: string) {
      const tip = makeCommit();
      render(<BranchesPanel refs={{ "p/main": tip.hash }} commits={[tip]} loading={false} projectId={projectId} />);
      return tip;
    }

    it("creates the ref under the project namespace and closes the form", async () => {
      const spy = vi.spyOn(api, "createRef").mockResolvedValue(undefined);
      const user = userEvent.setup();
      const tip = setup("p");
      await user.click(screen.getByRole("button", { name: "Branch from here" }));
      expect(screen.getByText(/New branch from/)).toBeInTheDocument();
      await user.type(screen.getByPlaceholderText("branch-name"), " feature ");
      await user.click(screen.getByRole("button", { name: "Create" }));
      expect(spy).toHaveBeenCalledWith("p/feature", tip.hash);
      await vi.waitFor(() => expect(screen.queryByText(/New branch from/)).not.toBeInTheDocument());
      spy.mockRestore();
    });

    it("ignores an empty name, reports failures, and can be cancelled", async () => {
      const spy = vi.spyOn(api, "createRef").mockRejectedValueOnce(new Error("exists")).mockRejectedValueOnce("odd");
      const user = userEvent.setup();
      setup();
      await user.click(screen.getByRole("button", { name: "Branch from here" }));
      await user.click(screen.getByRole("button", { name: "Create" }));
      expect(spy).not.toHaveBeenCalled();
      await user.type(screen.getByPlaceholderText("branch-name"), "x");
      await user.click(screen.getByRole("button", { name: "Create" }));
      expect(await screen.findByText("exists")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Create" }));
      expect(await screen.findByText("Failed to create branch")).toBeInTheDocument();
      expect(spy).toHaveBeenLastCalledWith("x", expect.any(String));
      await user.click(screen.getByRole("button", { name: "Cancel" }));
      expect(screen.queryByPlaceholderText("branch-name")).not.toBeInTheDocument();
      spy.mockRestore();
    });
  });
});
