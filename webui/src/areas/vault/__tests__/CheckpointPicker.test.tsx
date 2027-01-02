import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CheckpointPicker, type CheckpointRow } from "@/areas/vault/CheckpointPicker";

function row(overrides: Partial<CheckpointRow> = {}): CheckpointRow {
  return {
    iteration: 1,
    commitHash: "a".repeat(64),
    rel_path: "weights/model.safetensors",
    weightHash: "b".repeat(64),
    ...overrides,
  };
}

describe("CheckpointPicker", () => {
  it("shows a loading state when there are no rows yet", () => {
    render(<CheckpointPicker rows={[]} loading={true} slotA={null} slotB={null} onSlotChange={vi.fn()} />);
    expect(screen.getByText("Loading checkpoints…")).toBeInTheDocument();
  });

  it("shows an empty state when loading is done and there are no checkpoints", () => {
    render(<CheckpointPicker rows={[]} loading={false} slotA={null} slotB={null} onSlotChange={vi.fn()} />);
    expect(screen.getByText("No model checkpoints found")).toBeInTheDocument();
  });

  it("clicking a row fills slot A first, then slot B", async () => {
    const user = userEvent.setup();
    const onSlotChange = vi.fn();
    const rows = [
      row({ iteration: 1, rel_path: "weights/model-a.safetensors" }),
      row({ iteration: 2, rel_path: "weights/model-b.safetensors", weightHash: "c".repeat(64) }),
    ];

    render(<CheckpointPicker rows={rows} loading={false} slotA={null} slotB={null} onSlotChange={onSlotChange} />);
    await user.click(screen.getByText("weights/model-a.safetensors"));

    expect(onSlotChange).toHaveBeenCalledWith("A", rows[0]);
  });

  it("clicking a row fills slot B when slot A is already taken", async () => {
    const user = userEvent.setup();
    const onSlotChange = vi.fn();
    const rows = [row({ iteration: 1 }), row({ iteration: 2, rel_path: "weights/model2.safetensors" })];

    render(<CheckpointPicker rows={rows} loading={false} slotA={rows[0]} slotB={null} onSlotChange={onSlotChange} />);
    await user.click(screen.getByText("weights/model2.safetensors"));

    expect(onSlotChange).toHaveBeenCalledWith("B", rows[1]);
  });

  it("clearing a filled slot calls onSlotChange with null", async () => {
    const user = userEvent.setup();
    const onSlotChange = vi.fn();
    const filled = row();

    render(<CheckpointPicker rows={[filled]} loading={false} slotA={filled} slotB={null} onSlotChange={onSlotChange} />);
    await user.click(screen.getByLabelText("Clear Slot A"));

    expect(onSlotChange).toHaveBeenCalledWith("A", null);
  });

  it("omits the 'Compare by hash' form entirely when onResolveHash isn't given", () => {
    render(<CheckpointPicker rows={[]} loading={false} slotA={null} slotB={null} onSlotChange={vi.fn()} />);
    expect(screen.queryByLabelText("Compare by hash")).not.toBeInTheDocument();
  });

  it("submits the typed hash to onResolveHash for the next open slot, then clears the input", async () => {
    const user = userEvent.setup();
    const onResolveHash = vi.fn();
    render(
      <CheckpointPicker
        rows={[]}
        loading={false}
        slotA={null}
        slotB={null}
        onSlotChange={vi.fn()}
        onResolveHash={onResolveHash}
      />
    );

    const input = screen.getByLabelText("Compare by hash");
    await user.type(input, "deadbeef");
    await user.click(screen.getByRole("button", { name: "Load into Slot A" }));

    expect(onResolveHash).toHaveBeenCalledWith("deadbeef", "A");
    expect(input).toHaveValue("");
  });

  it("targets Slot B once Slot A is already filled", async () => {
    const user = userEvent.setup();
    const onResolveHash = vi.fn();
    const filled = row();
    render(
      <CheckpointPicker
        rows={[filled]}
        loading={false}
        slotA={filled}
        slotB={null}
        onSlotChange={vi.fn()}
        onResolveHash={onResolveHash}
      />
    );

    await user.type(screen.getByLabelText("Compare by hash"), "cafef00d");
    await user.click(screen.getByRole("button", { name: "Load into Slot B" }));

    expect(onResolveHash).toHaveBeenCalledWith("cafef00d", "B");
  });

  it("shows a lookup error message next to the form when given", () => {
    render(
      <CheckpointPicker
        rows={[]}
        loading={false}
        slotA={null}
        slotB={null}
        onSlotChange={vi.fn()}
        onResolveHash={vi.fn()}
        hashLookupError="Commit not found: deadbeef"
      />
    );
    expect(screen.getByText("Commit not found: deadbeef")).toBeInTheDocument();
  });
  it("clicking a row when both slots are full replaces slot A", async () => {
    const user = userEvent.setup();
    const onSlotChange = vi.fn();
    const a = row({ rel_path: "a.safetensors" });
    const b = row({ rel_path: "b.safetensors", weightHash: "c".repeat(64) });
    const c = row({ rel_path: "c.safetensors", weightHash: "d".repeat(64) });
    render(<CheckpointPicker rows={[a, b, c]} loading={false} slotA={a} slotB={b} onSlotChange={onSlotChange} />);
    await user.click(screen.getByText("c.safetensors"));
    expect(onSlotChange).toHaveBeenCalledWith("A", c);
  });

  it("clears slot B from its own clear button", async () => {
    const user = userEvent.setup();
    const onSlotChange = vi.fn();
    const a = row({ rel_path: "a.safetensors" });
    const b = row({ rel_path: "b.safetensors", weightHash: "c".repeat(64) });
    render(<CheckpointPicker rows={[a, b]} loading={false} slotA={a} slotB={b} onSlotChange={onSlotChange} />);
    const clears = screen.getAllByRole("button", { name: /clear/i });
    await user.click(clears[clears.length - 1]);
    expect(onSlotChange).toHaveBeenCalledWith("B", null);
  });

  it("does not resolve an empty hash", () => {
    const onResolveHash = vi.fn();
    const { container } = render(
      <CheckpointPicker rows={[]} loading={false} slotA={null} slotB={null} onSlotChange={vi.fn()} onResolveHash={onResolveHash} />
    );
    fireEvent.submit(container.querySelector("form") as HTMLFormElement);
    expect(onResolveHash).not.toHaveBeenCalled();
  });

  describe("drag and drop", () => {
    const MIME = "application/x-aether-checkpoint";

    function slots(container: HTMLElement) {
      return container.querySelectorAll(".diff-slot");
    }

    it("drops a serialized checkpoint into the chosen slot", () => {
      const onSlotChange = vi.fn();
      const dropped = row({ rel_path: "dragged.safetensors" });
      const { container } = render(<CheckpointPicker rows={[]} loading={false} slotA={null} slotB={null} onSlotChange={onSlotChange} />);
      fireEvent.dragOver(slots(container)[1]);
      fireEvent.drop(slots(container)[1], { dataTransfer: { getData: () => JSON.stringify(dropped) } });
      expect(onSlotChange).toHaveBeenCalledWith("B", dropped);
    });

    it("ignores empty and malformed drops", () => {
      const onSlotChange = vi.fn();
      const { container } = render(<CheckpointPicker rows={[]} loading={false} slotA={null} slotB={null} onSlotChange={onSlotChange} />);
      fireEvent.drop(slots(container)[0], { dataTransfer: { getData: () => "" } });
      fireEvent.drop(slots(container)[0], { dataTransfer: { getData: () => "{not json" } });
      expect(onSlotChange).not.toHaveBeenCalled();
    });

    it("starts a drag by serializing the row", () => {
      const r = row({ rel_path: "drag-me.safetensors" });
      const store: Record<string, string> = {};
      const dataTransfer = { setData: (k: string, v: string) => { store[k] = v; }, effectAllowed: "" };
      render(<CheckpointPicker rows={[r]} loading={false} slotA={null} slotB={null} onSlotChange={vi.fn()} />);
      const rowEl = screen.getByText("drag-me.safetensors").closest(".checkpoint-row") as HTMLElement;
      const event = createEvent.dragStart(rowEl);
      Object.defineProperty(event, "dataTransfer", { value: dataTransfer });
      fireEvent(rowEl, event);
      expect(JSON.parse(store[MIME])).toEqual(r);
      expect(dataTransfer.effectAllowed).toBe("copy");
    });
  });
});
