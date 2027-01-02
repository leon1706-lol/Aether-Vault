import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { formatDriftTooltip, formatYTick, LayerDriftChart } from "@/areas/vault/LayerDriftChart";
import type { LayerDiff } from "@/areas/vault/diffWeights";

// recharts' <ResponsiveContainer> resolves to a 0x0 box under jsdom, so these tests stick
// to what's verifiable without real chart dimensions: the empty-state path and the
// always-rendered legend/notice text.
describe("LayerDriftChart", () => {
  it("shows an empty state when there are no layers", () => {
    render(<LayerDriftChart layers={[]} />);
    expect(screen.getByText("No per-layer data for this file.")).toBeInTheDocument();
  });

  it("renders the 4-status legend for non-empty layers", () => {
    const layers: LayerDiff[] = [{ name: "layer1", status: "changed", size: 10 }];
    render(<LayerDriftChart layers={layers} />);
    expect(screen.getByText("Unchanged")).toBeInTheDocument();
    expect(screen.getByText("Changed")).toBeInTheDocument();
    expect(screen.getByText("Added")).toBeInTheDocument();
    expect(screen.getByText("Removed")).toBeInTheDocument();
  });

  it("progressively reveals a large layer set instead of permanently hiding the tail", async () => {
    const layers: LayerDiff[] = Array.from({ length: 4001 }, (_, i) => ({
      name: `layer${i}`,
      status: "unchanged" as const,
      size: 1,
    }));
    render(<LayerDriftChart layers={layers} />);
    expect(screen.getByText(/Rendering \d+ of 4001 layers…/)).toBeInTheDocument();
    // A longer-than-default timeout: React 19's per-tick overhead can need more than
    // 1000ms for jsdom to fire all 5 rAF-driven reveal ticks.
    await waitFor(() => {
      expect(screen.queryByText(/Rendering \d+ of 4001 layers…/)).not.toBeInTheDocument();
    }, { timeout: 5000 });
  });
});

describe("LayerDriftChart formatters", () => {
  it("labels the y axis and builds tooltip text, tolerating missing data", () => {
    expect(formatYTick(0)).not.toBe("");
    expect(formatYTick(1)).not.toBe("");
    expect(formatYTick(0.5)).toBe("0.5");
    expect(formatDriftTooltip(1, "x", { payload: { name: "l1", status: "changed" } })).toEqual(["changed", "l1"]);
    expect(formatDriftTooltip(1, "x", undefined)).toEqual(["", ""]);
    expect(formatDriftTooltip(1, "x", {})).toEqual(["", ""]);
  });
});
