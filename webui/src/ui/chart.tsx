// One frame and one look for every chart; recharts draws inside it.
import { ResponsiveContainer } from "recharts";

export const SERIES_COLORS = ["#e58a38", "#8ab4f8", "#6fbf8b", "#c79bf2", "#e5b567", "#f08a80"];

export const CHART = {
  grid: { strokeDasharray: "3 3", stroke: "rgba(255,255,255,0.05)" },
  tick: { fill: "#9ca8ab", fontSize: 11 },
  axisLine: { stroke: "rgba(255,255,255,0.08)" },
  tooltip: {
    background: "#141414",
    border: "1px solid rgba(255,255,255,0.1)",
    borderRadius: 8,
    fontSize: 12,
    color: "#f5f5f2",
  },
  tooltipLabel: { color: "#e58a38", fontFamily: "var(--font-mono)", marginBottom: 4 },
  legend: { fontSize: 12, color: "#9ca8ab", paddingTop: 8 },
} as const;

export function ChartFrame({ height, children }: { height: number; children: React.ReactElement }) {
  return (
    <div className="chart-container" style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">{children}</ResponsiveContainer>
    </div>
  );
}
