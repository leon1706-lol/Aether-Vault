import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GraphCanvas, linePath } from "../GraphCanvas";
import { StatTile } from "../StatTile";

describe("shared parts", () => {
  it("draws a tile with and without its extras", () => {
    const { container, rerender } = render(<StatTile label="Jobs" value={3} sub="waiting" accent="accent-teal" className="wide" />);
    expect(screen.getByText("waiting")).toBeInTheDocument();
    expect(container.querySelector(".stat-card.wide .stat-value.accent-teal")).toHaveTextContent("3");
    rerender(<StatTile label="Jobs" value={4} />);
    expect(container.querySelector(".stat-sub")).toBeNull();
    expect(container.querySelector(".stat-card")?.className).toBe("stat-card");
  });

  it("draws dots and lines, curved only between lanes", () => {
    expect(linePath({ x1: 1, y1: 0, x2: 1, y2: 10 })).toBe("M 1 0 L 1 10");
    expect(linePath({ x1: 1, y1: 0, x2: 9, y2: 10 })).toBe("M 1 0 C 1 5 9 5 9 10");
    const { container } = render(
      <GraphCanvas width={20} height={20} radius={3} dots={[{ key: "a", x: 1, y: 1, color: "red" }]}
        lines={[{ x1: 1, y1: 1, x2: 1, y2: 9, color: "red" }]} />
    );
    expect(container.querySelectorAll("circle")).toHaveLength(2);
    expect(container.querySelectorAll("path")).toHaveLength(1);
  });
});
