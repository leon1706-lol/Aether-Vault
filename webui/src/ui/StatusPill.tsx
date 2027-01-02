export type Tone = "ok" | "warn" | "err" | "info" | "accent";

export function StatusPill({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return <span className={`pill pill-${tone}`}>{children}</span>;
}
