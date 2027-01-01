// Reads the two files `av benchmark --save-json` writes. Every measured number there is "lower is better".

export interface Measure {
  group: string;
  name: string;
  value: number;
  unit: "ms" | "s" | "bytes" | "MB" | "";
  /** AV Lite reports name the most a value may be. */
  limit?: number;
}

export interface Report {
  file: string;
  machine: string | null;
  measures: Measure[];
}

/** The same margin `av benchmark --baseline` uses before it calls something slower. */
export const REGRESSION_RATIO = 1.5;

type Json = Record<string, unknown>;
const record = (v: unknown): v is Json => !!v && typeof v === "object" && !Array.isArray(v);
const numbers = (v: unknown) =>
  record(v) ? Object.entries(v).filter((e): e is [string, number] => typeof e[1] === "number") : [];

const suffixUnit = (name: string): Measure["unit"] =>
  name.endsWith("_ms") ? "ms" : name.endsWith("_mb") ? "MB" : name.endsWith("_s") ? "s" : "";

export function parseReport(file: string, text: string): Report | null {
  let doc: unknown;
  try {
    doc = JSON.parse(text);
  } catch {
    return null;
  }
  if (!record(doc)) return null;
  if (record(doc.values) && record(doc.budgets)) {
    const budgets = doc.budgets;
    const measures = numbers(doc.values).map(([name, value]) => ({
      group: "AV Lite budgets", name: name.replace(/_(ms|mb|s)$/, "").replace(/_/g, " "), value,
      unit: suffixUnit(name), limit: typeof budgets[name] === "number" ? (budgets[name] as number) : undefined,
    }));
    return measures.length ? { file, machine: typeof doc.machine === "string" ? doc.machine : null, measures } : null;
  }
  const measures: Measure[] = [];
  for (const [bench, rows] of Object.entries(doc)) {
    const memory = bench === "_rss_mb";
    for (const [key, value] of Object.entries(record(rows) ? rows : {})) {
      if (memory) {
        for (const [operation, mb] of numbers(value)) {
          measures.push({ group: "Peak memory", name: `${key}: ${operation}`, value: mb, unit: "MB" });
        }
      } else if (typeof value === "number") {
        const bytes = key.startsWith("storage ") || key.startsWith("after commit");
        measures.push({ group: bench.replace(/_/g, " "), name: key, value, unit: bytes ? "bytes" : "ms" });
      }
    }
  }
  return measures.length ? { file, machine: null, measures } : null;
}

export function formatMeasure(value: number, unit: Measure["unit"]): string {
  if (unit === "bytes") {
    const step = value >= 1e9 ? [1e9, "GB"] : value >= 1e6 ? [1e6, "MB"] : [1e3, "KB"];
    return `${(value / (step[0] as number)).toFixed(1)} ${step[1]}`;
  }
  const shown = Number.isInteger(value) ? String(value) : value.toFixed(value < 10 ? 2 : 1);
  return unit ? `${shown} ${unit}` : shown;
}

/** How this value compares to the same measure of an earlier report, or null when there is none. */
export function change(measure: Measure, earlier: Report | null): number | null {
  const prior = earlier?.measures.find((m) => m.group === measure.group && m.name === measure.name);
  return prior && prior.value > 0 ? measure.value / prior.value : null;
}
