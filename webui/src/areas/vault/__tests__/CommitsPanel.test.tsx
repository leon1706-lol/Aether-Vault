import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CommitsPanel } from "@/areas/vault/CommitsPanel";
import type { Commit } from "@/areas/vault/data";

const { fetchCommitsPage, fetchCommit } = vi.hoisted(() => ({
  fetchCommitsPage: vi.fn(),
  fetchCommit: vi.fn(),
}));

vi.mock("@/areas/vault/data", async () => {
  const actual = await vi.importActual<typeof import("@/areas/vault/data")>("@/areas/vault/data");
  return { ...actual, fetchCommitsPage, fetchCommit };
});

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

describe("CommitsPanel", () => {
  it("loads and renders the first page of commits", async () => {
    const commit = makeCommit({ message: "implement feature X" });
    fetchCommitsPage.mockResolvedValueOnce({
      commits: [commit],
      total: 1,
      limit: 50,
      offset: 0,
      next_offset: null,
    });

    render(<CommitsPanel refs={{ main: commit.hash }} />);

    expect(screen.getByText("Loading commits…")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("implement feature X")).toBeInTheDocument());
    expect(screen.queryByText("Load more")).not.toBeInTheDocument();
  });

  it("shows a Load more button when the server reports more pages", async () => {
    const commit = makeCommit();
    fetchCommitsPage.mockResolvedValueOnce({
      commits: [commit],
      total: 2,
      limit: 50,
      offset: 0,
      next_offset: 50,
    });

    render(<CommitsPanel refs={{}} />);
    await waitFor(() => expect(screen.getByText("Load more")).toBeInTheDocument());
  });

  it("filters the loaded commits by the search box", async () => {
    const user = userEvent.setup();
    const a = makeCommit({ hash: "a".repeat(64), message: "fix bug in loader" });
    const b = makeCommit({ hash: "c".repeat(64), message: "add new feature" });
    fetchCommitsPage.mockResolvedValueOnce({
      commits: [a, b],
      total: 2,
      limit: 50,
      offset: 0,
      next_offset: null,
    });

    render(<CommitsPanel refs={{}} />);
    await waitFor(() => expect(screen.getByText("fix bug in loader")).toBeInTheDocument());

    await user.type(
      screen.getByPlaceholderText("Search loaded commits by message, author, or tag…"),
      "feature"
    );

    expect(screen.queryByText("fix bug in loader")).not.toBeInTheDocument();
    expect(screen.getByText("add new feature")).toBeInTheDocument();
  });

  it("expanding a commit row lazily fetches and shows its file tree", async () => {
    const user = userEvent.setup();
    const commit = makeCommit({
      hash: "a".repeat(64),
      tree: { "model.bin": { hash: "x".repeat(64), size: 100, type: "blob", layers: [] } },
    });
    fetchCommitsPage.mockResolvedValueOnce({
      commits: [commit],
      total: 1,
      limit: 50,
      offset: 0,
      next_offset: null,
    });
    fetchCommit.mockResolvedValueOnce(commit);

    render(<CommitsPanel refs={{}} />);
    await waitFor(() => expect(screen.getByText(commit.message)).toBeInTheDocument());

    await user.click(screen.getByText(commit.message));

    await waitFor(() => expect(screen.getByText("model.bin")).toBeInTheDocument());
    expect(screen.getByText("added")).toBeInTheDocument();
    expect(fetchCommit).toHaveBeenCalledWith(commit.hash);
  });
});

describe("CommitsPanel more flows", () => {
  const page = (commits: Commit[], next: number | null = null) => ({
    commits, total: commits.length, limit: 50, offset: 0, next_offset: next,
  });

  it("shows a load error, then paginates and reports a failed second page", async () => {
    fetchCommitsPage.mockReset();
    fetchCommitsPage.mockRejectedValueOnce(new Error("down"));
    const { unmount } = render(<CommitsPanel refs={{}} />);
    expect(await screen.findByText("down")).toBeInTheDocument();
    unmount();

    fetchCommitsPage.mockRejectedValueOnce("weird");
    const again = render(<CommitsPanel refs={{}} />);
    expect(await screen.findByText("Failed to load commits")).toBeInTheDocument();
    again.unmount();

    const user = userEvent.setup();
    const first = makeCommit({ hash: "1".repeat(64), message: "page one" });
    const second = makeCommit({ hash: "2".repeat(64), message: "page two" });
    fetchCommitsPage.mockResolvedValueOnce(page([first], 50));
    fetchCommitsPage.mockResolvedValueOnce(page([second], null));
    render(<CommitsPanel refs={{}} projectId="p" />);
    await user.click(await screen.findByText("Load more"));
    expect(await screen.findByText("page two")).toBeInTheDocument();
    expect(fetchCommitsPage).toHaveBeenLastCalledWith(50, 50, "p");
    expect(screen.queryByText("Load more")).not.toBeInTheDocument();
  });

  it("reports a failed load-more with its message and a generic fallback", async () => {
    const user = userEvent.setup();
    fetchCommitsPage.mockReset();
    fetchCommitsPage.mockResolvedValueOnce(page([makeCommit()], 50));
    fetchCommitsPage.mockRejectedValueOnce(new Error("page failed"));
    fetchCommitsPage.mockRejectedValueOnce(42);
    render(<CommitsPanel refs={{}} />);
    await user.click(await screen.findByText("Load more"));
    expect(await screen.findByText("page failed")).toBeInTheDocument();
    await user.click(screen.getByText("Load more"));
    expect(await screen.findByText("Failed to load more commits")).toBeInTheDocument();
  });

  it("filters by branch, tag and author and shows tag/metric badges", async () => {
    const user = userEvent.setup();
    const base = makeCommit({ hash: "a".repeat(64), message: "base", author: "ann" });
    const tip = makeCommit({
      hash: "b".repeat(64), message: "tip", author: "bob", parent_hash: base.hash,
      tags: ["release"], metrics: { loss: 0.123456, note: "ok", a: 1, b: 2, c: 3 }, timestamp: null,
    });
    const other = makeCommit({ hash: "c".repeat(64), message: "other", author: "cy" });
    fetchCommitsPage.mockReset();
    fetchCommitsPage.mockResolvedValueOnce(page([tip, base, other]));
    render(<CommitsPanel refs={{ main: tip.hash }} />);
    expect(await screen.findByText("🏷 release")).toBeInTheDocument();
    expect(screen.getByText("loss=0.12")).toBeInTheDocument();
    expect(screen.getByText("note=ok")).toBeInTheDocument();
    expect(screen.queryByText("c=3")).not.toBeInTheDocument();
    expect(screen.getByText("unknown")).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox"), "main");
    expect(screen.queryByText("other")).not.toBeInTheDocument();
    expect(screen.getByText("base")).toBeInTheDocument();
    await user.type(screen.getByPlaceholderText(/Search loaded commits/), "RELEASE");
    expect(screen.queryByText("base")).not.toBeInTheDocument();
    expect(screen.getByText("tip")).toBeInTheDocument();
    await user.clear(screen.getByPlaceholderText(/Search loaded commits/));
    await user.type(screen.getByPlaceholderText(/Search loaded commits/), "ann");
    expect(screen.getByText("base")).toBeInTheDocument();
  });

  it("diffs a commit's file tree against its parent and survives a failed detail fetch", async () => {
    const user = userEvent.setup();
    const entry = (hash: string) => ({ hash, size: 1, type: "artifact", layers: [] });
    const parent = makeCommit({ hash: "a".repeat(64), message: "parent", tree: { "same.bin": entry("s"), "gone.bin": entry("g"), "chg.bin": entry("1") } });
    const child = makeCommit({ hash: "b".repeat(64), message: "child", parent_hash: parent.hash, tree: { "same.bin": entry("s"), "new.bin": entry("n"), "chg.bin": entry("2") } });
    const lonely = makeCommit({ hash: "c".repeat(64), message: "lonely", tree: {} });
    fetchCommitsPage.mockReset();
    fetchCommit.mockReset();
    fetchCommitsPage.mockResolvedValueOnce(page([child, parent, lonely]));
    fetchCommit.mockImplementation(async (hash: string) => ({ [child.hash]: child, [parent.hash]: parent, [lonely.hash]: lonely }[hash]));
    render(<CommitsPanel refs={{}} />);
    await user.click(await screen.findByText("child"));
    for (const status of ["added", "removed", "changed", "unchanged"]) expect(await screen.findByText(status)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /child/ })); // the row closes the panel and opens it again
    await user.click(screen.getByRole("button", { name: /child/ }));
    expect(fetchCommit).toHaveBeenCalledTimes(2);
    await user.click(screen.getByText("lonely"));
    expect(await screen.findByText("No tracked files.")).toBeInTheDocument();
  });

  it("says so when a commit's detail cannot be loaded", async () => {
    const user = userEvent.setup();
    const c = makeCommit({ message: "broken" });
    fetchCommitsPage.mockReset();
    fetchCommit.mockReset();
    fetchCommitsPage.mockResolvedValueOnce(page([c]));
    fetchCommit.mockRejectedValue(new Error("nope"));
    render(<CommitsPanel refs={{}} />);
    await user.click(await screen.findByText("broken"));
    expect(await screen.findByText("Failed to load detail.")).toBeInTheDocument();
  });
});
