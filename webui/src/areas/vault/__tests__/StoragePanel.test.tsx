import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { StoragePanel } from "@/areas/vault/StoragePanel";
import type { Commit } from "@/areas/vault/data";

const { fetchCommit } = vi.hoisted(() => ({ fetchCommit: vi.fn() }));

vi.mock("@/areas/vault/data", async () => {
  const actual = await vi.importActual<typeof import("@/areas/vault/data")>("@/areas/vault/data");
  return { ...actual, fetchCommit };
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

describe("StoragePanel", () => {
  it("shows a loading state when there is no stats response yet", () => {
    render(<StoragePanel stats={null} commits={[]} loading={true} />);
    expect(screen.getByText("Loading storage stats…")).toBeInTheDocument();
  });

  it("renders store-wide headline stats from the dashboard's already-fetched stats", () => {
    render(
      <StoragePanel
        stats={{ total_objects: 42, total_size_bytes: 2048 }}
        commits={[]}
        loading={false}
      />
    );
    expect(screen.getByText("42")).toBeInTheDocument();
    expect(screen.getByText("2 KB")).toBeInTheDocument();
  });

  it("buckets the latest commit's tracked files by extension", async () => {
    const commit = makeCommit({
      hash: "a".repeat(64),
      tree: {
        "model.bin": { hash: "x".repeat(64), size: 1000, type: "blob", layers: [] },
        "data.csv": { hash: "y".repeat(64), size: 500, type: "blob", layers: [] },
      },
    });
    fetchCommit.mockResolvedValueOnce(commit);

    render(
      <StoragePanel
        stats={{ total_objects: 2, total_size_bytes: 1500 }}
        commits={[commit]}
        loading={false}
      />
    );

    await waitFor(() => expect(screen.getByText("File-Type Breakdown")).toBeInTheDocument());
    expect(screen.getByText(".bin")).toBeInTheDocument();
    expect(screen.getByText(".csv")).toBeInTheDocument();
    expect(fetchCommit).toHaveBeenCalledWith(commit.hash);
  });

  it("labels the breakdown as latest-snapshot only, not store-wide", () => {
    render(<StoragePanel stats={{ total_objects: 0, total_size_bytes: 0 }} commits={[]} loading={false} />);
    expect(screen.getByText(/latest commit's tracked files/)).toBeInTheDocument();
  });
});

describe("StoragePanel snapshot detail", () => {
  it("counts layer hashes, labels extensionless files and survives a failed detail fetch", async () => {
    const layered = makeCommit({
      hash: "d".repeat(64),
      tree: {
        "model.safetensors": { hash: "m".repeat(64), size: 30, type: "artifact", layers: [
          { name: "l1", hash: "1".repeat(64), size: 10 }, { name: "l2", hash: "2".repeat(64), size: 20 },
        ] },
        LICENSE: { hash: "z".repeat(64), size: 5, type: "blob", layers: [] },
      },
    });
    fetchCommit.mockResolvedValueOnce(layered);
    render(<StoragePanel stats={{ total_objects: 3, total_size_bytes: 35 }} commits={[layered]} loading={false} />);
    expect(await screen.findByText(/model\.safetensors :: l2/)).toBeInTheDocument();
    expect(screen.getByText(".(none)")).toBeInTheDocument();
  });

  it("reports why the snapshot could not be read", async () => {
    const c = makeCommit({ hash: "e".repeat(64) });
    fetchCommit.mockRejectedValueOnce(new Error("nope"));
    const { unmount } = render(<StoragePanel stats={{ total_objects: 1, total_size_bytes: 1 }} commits={[c]} loading={false} />);
    expect(await screen.findByText(/nope/)).toBeInTheDocument();
    unmount();
    fetchCommit.mockRejectedValueOnce("odd");
    render(<StoragePanel stats={{ total_objects: 1, total_size_bytes: 1 }} commits={[makeCommit({ hash: "f".repeat(64) })]} loading={false} />);
    expect(await screen.findByText(/Failed to load snapshot detail/)).toBeInTheDocument();
  });

  it("does not fetch anything with no commits", () => {
    fetchCommit.mockClear();
    render(<StoragePanel stats={{ total_objects: 0, total_size_bytes: 0 }} commits={[]} loading={false} />);
    expect(fetchCommit).not.toHaveBeenCalled();
  });
});
