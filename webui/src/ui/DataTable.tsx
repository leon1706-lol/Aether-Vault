"use client";

import { useState } from "react";
import { t } from "@/lib/i18n";

export interface Column<Row> {
  key: string;
  label: string;
  /** What the column sorts and filters by. */
  value: (row: Row) => string | number;
  render?: (row: Row) => React.ReactNode;
}

/** A sortable, filterable table whose rows work with the mouse and with the arrow keys and Enter. */
export function DataTable<Row>({ label, rows, columns, rowKey, selected, onSelect, filter, testId = (row) => `row-${rowKey(row)}` }: {
  label: string;
  rows: Row[];
  columns: Column<Row>[];
  rowKey: (row: Row) => string;
  selected?: string | null;
  onSelect?: (row: Row) => void;
  /** Placeholder of a search field over all columns. */
  filter?: string;
  testId?: (row: Row) => string;
}) {
  const [sort, setSort] = useState<{ key: string; down: boolean } | null>(null);
  const [text, setText] = useState("");
  const words = text.toLowerCase().trim();
  let shown = words
    ? rows.filter((row) => columns.some((c) => String(c.value(row)).toLowerCase().includes(words)))
    : rows;
  const column = columns.find((c) => c.key === sort?.key);
  if (sort && column) {
    shown = [...shown].sort((a, b) => {
      const x = column.value(a);
      const y = column.value(b);
      const order = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return sort.down ? -order : order;
    });
  }

  function onKey(e: React.KeyboardEvent<HTMLTableRowElement>, row: Row) {
    if (e.key === "Enter") return onSelect?.(row);
    const next = e.key === "ArrowDown" ? e.currentTarget.nextElementSibling
      : e.key === "ArrowUp" ? e.currentTarget.previousElementSibling : null;
    if (next) {
      e.preventDefault();
      (next as HTMLElement).focus();
    }
  }

  return (
    <div>
      {filter && (
        <input className="table-filter" type="search" aria-label={filter} placeholder={filter} value={text}
          onChange={(e) => setText(e.target.value)} />
      )}
      <div className="table-scroll">
        <table className="data-table" aria-label={label}>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.key} aria-sort={sort?.key === c.key ? (sort.down ? "descending" : "ascending") : "none"}>
                  <button type="button" onClick={() => setSort({ key: c.key, down: sort?.key === c.key && !sort.down })}>
                    {c.label}
                    {sort?.key === c.key && (sort.down ? " ↓" : " ↑")}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => (
              <tr key={rowKey(row)} data-testid={testId(row)} tabIndex={onSelect ? 0 : undefined}
                className={selected === rowKey(row) ? "selected" : undefined}
                onClick={() => onSelect?.(row)} onKeyDown={(e) => onKey(e, row)}>
                {columns.map((c) => <td key={c.key}>{c.render ? c.render(row) : c.value(row)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!shown.length && <p className="muted">{t("table.noMatch")}</p>}
    </div>
  );
}
