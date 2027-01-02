// A graph drawn at given places: the caller decides the layout, this draws dots and the lines between them.

export interface GraphDot {
  key: string;
  x: number;
  y: number;
  color: string;
}

export interface GraphLine {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  color: string;
}

/** Straight down a lane, curved from one lane to another. */
export function linePath({ x1, y1, x2, y2 }: Omit<GraphLine, "color">): string {
  const midY = (y1 + y2) / 2;
  if (x1 === x2) return `M ${x1} ${y1} L ${x2} ${y2}`;
  return `M ${x1} ${y1} C ${x1} ${midY} ${x2} ${midY} ${x2} ${y2}`;
}

export function GraphCanvas({ width, height, dots, lines, radius }: {
  width: number;
  height: number;
  dots: GraphDot[];
  lines: GraphLine[];
  radius: number;
}) {
  return (
    <svg width={width} height={height} style={{ overflow: "visible" }}>
      {lines.map((line, i) => (
        <path key={i} d={linePath(line)} fill="none" stroke={line.color} strokeWidth="2" opacity="0.5" />
      ))}
      {dots.map((dot) => (
        <g key={dot.key}>
          <circle cx={dot.x} cy={dot.y} r={radius + 4} fill={dot.color} opacity={0.12} />
          <circle cx={dot.x} cy={dot.y} r={radius} fill={dot.color} stroke="var(--bg-surface)" strokeWidth="2" />
        </g>
      ))}
    </svg>
  );
}
