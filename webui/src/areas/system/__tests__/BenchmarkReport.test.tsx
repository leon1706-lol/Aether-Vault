import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { BenchmarkReport, REPORT_STORAGE_KEY } from "@/areas/system/BenchmarkReport";
import { change, formatMeasure, parseReport } from "@/areas/system/benchmarkFile";

const snapshot = {
  hashing_throughput: { "hash 1 GB": 120, note: null },
  storage_footprint_curve: { "after commit 1": 2_500_000_000 },
  safetensors_dedup: { "storage after 6 fine-tune commits": 4_200_000 },
  empty: null,
  _rss_mb: { hashing_throughput: { "hash 1 GB": 80 } },
};
const lite = {
  machine: "test box",
  values: { footprint_mb: 70, cold_version_ms: 5.4, add_commit_s: 3, extra_processes: 0 },
  budgets: { footprint_mb: 60, cold_version_ms: 7 },
};
const file = (name: string, doc: unknown) => new File([typeof doc === "string" ? doc : JSON.stringify(doc)], name, { type: "application/json" });

beforeEach(() => window.localStorage.clear());

describe("benchmark files", () => {
  it("reads both report shapes and refuses anything else", () => {
    expect(parseReport("a", JSON.stringify(snapshot))!.measures.map((m) => [m.name, m.unit])).toEqual([
      ["hash 1 GB", "ms"], ["after commit 1", "bytes"], ["storage after 6 fine-tune commits", "bytes"],
      ["hashing_throughput: hash 1 GB", "MB"],
    ]);
    const report = parseReport("b", JSON.stringify(lite))!;
    expect(report.machine).toBe("test box");
    expect(report.measures.map((m) => [m.name, m.unit, m.limit])).toEqual([
      ["footprint", "MB", 60], ["cold version", "ms", 7], ["add commit", "s", undefined], ["extra processes", "", undefined],
    ]);
    expect(parseReport("c", JSON.stringify({ ...lite, machine: 1 }))!.machine).toBeNull();
    for (const bad of ["not json", "[]", "{}", '{"values":{},"budgets":{}}', '{"a":"b"}']) expect(parseReport("d", bad)).toBeNull();
  });

  it("formats values and compares only what both reports measured", () => {
    expect([formatMeasure(2.5e9, "bytes"), formatMeasure(4.2e6, "bytes"), formatMeasure(900, "bytes")]).toEqual(["2.5 GB", "4.2 MB", "0.9 KB"]);
    expect([formatMeasure(120, "ms"), formatMeasure(5.4, "ms"), formatMeasure(41.21, "ms"), formatMeasure(0, "")]).toEqual(["120 ms", "5.40 ms", "41.2 ms", "0"]);
    const report = parseReport("a", JSON.stringify(snapshot))!;
    expect(change(report.measures[0], report)).toBe(1);
    expect(change(report.measures[0], null)).toBeNull();
    expect(change({ group: "x", name: "y", value: 1, unit: "" }, report)).toBeNull();
  });
});

describe("BenchmarkReport", () => {
  it("shows a saved report, compares an earlier one and remembers it", async () => {
    const view = render(<BenchmarkReport />);
    expect(screen.getByText(/to read it here/)).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Open a report"), file("new.json", snapshot));
    expect(within(screen.getByRole("table", { name: "storage footprint curve" })).getByText("2.5 GB")).toBeInTheDocument();

    await userEvent.upload(screen.getByLabelText("Compare with an earlier one"), file("old.json", { hashing_throughput: { "hash 1 GB": 60 } }));
    expect(screen.getByText(/compared with old\.json: 1 slower or larger/)).toBeInTheDocument();
    expect(screen.getByText("2.00×")).toBeInTheDocument();
    expect(screen.getByText("Worse")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Compare with an earlier one"), file("same.json", snapshot));
    expect(screen.getByText(/nothing got worse/)).toBeInTheDocument();
    view.unmount();

    render(<BenchmarkReport />);
    expect(screen.getByText("new.json")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Close report" }));
    expect(window.localStorage.getItem(REPORT_STORAGE_KEY)).toBeNull();
  });

  it("marks an AV Lite value over its limit and names a file it cannot read", async () => {
    render(<BenchmarkReport />);
    await userEvent.upload(screen.getByLabelText("Open a report"), file("notes.json", "hello"));
    expect(screen.getByRole("alert")).toHaveTextContent("notes.json is not a benchmark report.");
    await userEvent.upload(screen.getByLabelText("Open a report"), file("lite.json", lite));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText(/test box/)).toBeInTheDocument();
    expect(screen.getByText("Over limit")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Compare with an earlier one"), file("x.json", "{}"));
    expect(screen.getByRole("alert")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Compare with an earlier one"), file("e.json", { a: { b: 1 } }));
    expect(screen.getAllByText("–").length).toBeGreaterThan(2);
    await userEvent.upload(screen.getByLabelText("Open a report"), []);
    expect(screen.getByText(/lite\.json/)).toBeInTheDocument();
  });

  it("starts empty when what was stored is broken", () => {
    for (const broken of ["{", '{"file":"x"}']) {
      window.localStorage.setItem(REPORT_STORAGE_KEY, broken);
      const view = render(<BenchmarkReport />);
      expect(screen.queryByRole("button", { name: "Close report" })).toBeNull();
      view.unmount();
    }
  });
});
