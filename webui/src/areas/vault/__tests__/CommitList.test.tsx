import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CommitList } from "@/areas/vault/CommitList";
import type { Commit } from "@/areas/vault/data";

function makeCommit(overrides: Partial<Commit> = {}): Commit {
  return {
    hash: "a".repeat(64),
    message: "first commit",
    author: "tester",
    timestamp: new Date().toISOString(),
    parent_hash: null,
    root_tree_hash: "b".repeat(64),
    tags: [],
    metrics: {},
    ...overrides,
  };
}

describe("CommitList", () => {
  it("shows a loading state when there are no commits yet", () => {
    render(<CommitList commits={[]} loading={true} />);
    expect(screen.getByText("Loading commits…")).toBeInTheDocument();
  });

  it("shows an empty state when loading is done and there are no commits", () => {
    render(<CommitList commits={[]} loading={false} />);
    expect(screen.getByText("No commits yet")).toBeInTheDocument();
  });

  it("shows an error state instead of the empty state when a fetch failed", () => {
    render(<CommitList commits={[]} loading={false} error="registry unreachable" />);
    expect(screen.getByText("⚠ registry unreachable")).toBeInTheDocument();
    expect(screen.queryByText("No commits yet")).not.toBeInTheDocument();
  });

  it("prefers real data over an error when both are present", () => {
    render(<CommitList commits={[makeCommit()]} loading={false} error="stale error" />);
    expect(screen.getByText("first commit")).toBeInTheDocument();
    expect(screen.queryByText("⚠ stale error")).not.toBeInTheDocument();
  });

  it("renders the commit message, tags, and metrics", () => {
    const commit = makeCommit({ tags: ["v1"], metrics: { sharpe: 2.5 } });
    render(<CommitList commits={[commit]} loading={false} />);
    expect(screen.getByText("first commit")).toBeInTheDocument();
    expect(screen.getByText("🏷 v1")).toBeInTheDocument();
    expect(screen.getByText("sharpe=2.50")).toBeInTheDocument();
  });

  it("shows 'just now' for a commit timestamped this instant", () => {
    render(<CommitList commits={[makeCommit()]} loading={false} />);
    expect(screen.getByText("just now")).toBeInTheDocument();
  });
});

describe("CommitList relative times", () => {
  it("formats minutes, hours, days and older dates", () => {
    const ago = (ms: number) => new Date(Date.now() - ms).toISOString();
    const commits = [
      makeCommit({ hash: "1".repeat(64), message: "m1", timestamp: ago(5_000) }),
      makeCommit({ hash: "2".repeat(64), message: "m2", timestamp: ago(10 * 60_000) }),
      makeCommit({ hash: "3".repeat(64), message: "m3", timestamp: ago(5 * 3_600_000) }),
      makeCommit({ hash: "4".repeat(64), message: "m4", timestamp: ago(4 * 86_400_000) }),
      makeCommit({ hash: "5".repeat(64), message: "m5", timestamp: ago(60 * 86_400_000) }),
    ];
    render(<CommitList commits={commits} loading={false} />);
    for (const text of ["just now", "10m ago", "5h ago", "4d ago"]) expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.getByText(new Date(commits[4].timestamp as string).toLocaleDateString())).toBeInTheDocument();
  });
});
