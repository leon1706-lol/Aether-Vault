import { t } from "@/lib/i18n";

const cell = (value: unknown) =>
  value === null || value === undefined ? "–" : typeof value === "object" ? JSON.stringify(value) : String(value);

/** Lists as tables, records as name/value pairs, anything else as text. */
export function DataView({ data }: { data: unknown }) {
  if (data === null || data === undefined || data === "") return null;
  if (Array.isArray(data)) {
    if (data.length === 0) return <p className="muted">{t("view.empty")}</p>;
    if (data.every((row) => row && typeof row === "object" && !Array.isArray(row))) {
      const columns = [...new Set(data.flatMap((row) => Object.keys(row as object)))];
      return (
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>{columns.map((c) => <th key={c}>{c.replaceAll("_", " ")}</th>)}</tr>
            </thead>
            <tbody>
              {data.map((row, i) => (
                <tr key={i}>{columns.map((c) => <td key={c}>{cell((row as Record<string, unknown>)[c])}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    return <pre className="output">{data.map(cell).join("\n")}</pre>;
  }
  if (typeof data === "object") {
    return (
      <dl className="data-list">
        {Object.entries(data as object).map(([name, value]) => (
          <div key={name}>
            <dt>{name.replaceAll("_", " ")}</dt>
            <dd>{value && typeof value === "object" ? <DataView data={value} /> : cell(value)}</dd>
          </div>
        ))}
      </dl>
    );
  }
  return <pre className="output">{String(data)}</pre>;
}
