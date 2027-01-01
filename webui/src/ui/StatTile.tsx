/** One figure with its label and, under it, what it means. */
export function StatTile({ label, value, sub, accent, className, valueStyle }: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  /** One of the `accent-*` colour classes. */
  accent?: string;
  className?: string;
  valueStyle?: React.CSSProperties;
}) {
  return (
    <div className={className ? `stat-card ${className}` : "stat-card"}>
      <div className="stat-label">{label}</div>
      <div className={accent ? `stat-value ${accent}` : "stat-value"} style={valueStyle}>{value}</div>
      {sub !== undefined && <div className="stat-sub">{sub}</div>}
    </div>
  );
}
