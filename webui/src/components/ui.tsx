"use client";

// Small building blocks shared by the account, admin and command screens.
import { useCallback, useEffect, useState } from "react";
import { needsConnect } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { AppShell } from "@/components/AppShell";

/** A routed screen: inside the app's shell, except before the first connection and for `bare` pages. */
export function Page({ title, children, nav = "", description, actions, bare = false }: {
  title: string;
  children: React.ReactNode;
  /** Navigation id that this screen belongs to. */
  nav?: string;
  description?: string;
  actions?: React.ReactNode;
  bare?: boolean;
}) {
  // Before the first connection every link would only bounce back to the connect screen.
  const connectFirst = useClientValue<boolean | null>(needsConnect, null);
  const body = (
    <div className="screen">
      <header className="screen-head">
        <div>
          <h1>{title}</h1>
          {description && <p className="muted">{description}</p>}
          {connectFirst && <p className="muted">Connect to a registry first; the other screens open after that.</p>}
        </div>
        {actions && <div className="button-row">{actions}</div>}
      </header>
      {children}
    </div>
  );
  return <AppShell active={nav} title={title} bare={bare || connectFirst}>{body}</AppShell>;
}

/** Views of one screen. */
export function SubNav<T extends string>({ label, views, value, onChange }: {
  label: string;
  views: readonly (readonly [T, string])[];
  value: T;
  onChange: (view: T) => void;
}) {
  return (
    <div className="tab-bar" role="tablist" aria-label={label}>
      {views.map(([id, name]) => (
        <button key={id} type="button" role="tab" aria-selected={value === id}
          className={`tab-btn${value === id ? " active" : ""}`} onClick={() => onChange(id)}>
          {name}
        </button>
      ))}
    </div>
  );
}

export type Tone = "ok" | "warn" | "err" | "info" | "accent";

export function StatusPill({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return <span className={`pill pill-${tone}`}>{children}</span>;
}

/** Everything about the selected row; Escape or the button closes it. */
export function DetailPanel({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <aside className="card detail-panel" aria-label={title}>
      <div className="section-header">
        <h2 className="card-title">{title}</h2>
        <button type="button" className="icon-btn" aria-label="Close details" onClick={onClose}>✕</button>
      </div>
      {children}
    </aside>
  );
}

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
      {!shown.length && <p className="muted">Nothing matches.</p>}
    </div>
  );
}

export function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="card screen-section" aria-label={title}>
      <h2 className="card-title">{title}</h2>
      {children}
    </section>
  );
}

export function Field(props: { label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  const { label, ...input } = props;
  return (
    <label className="field">
      <span>{label}</span>
      <input {...input} />
    </label>
  );
}

export const money = (cents: number, currency = "eur") =>
  new Intl.NumberFormat("en", { style: "currency", currency: currency.toUpperCase() }).format(cents / 100);

export const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Loads once and on demand; `error` holds why it could not. */
export function useLoad<T>(load: () => Promise<T>, when = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const [fn] = useState(() => load);
  useEffect(() => {
    if (!when) return;
    let current = true;
    fn().then(
      (value) => {
        if (!current) return;
        setData(value);
        setError(null);
      },
      (e) => current && setError(message(e))
    );
    return () => {
      current = false;
    };
  }, [fn, when, round]);
  return { data, error, reload: useCallback(() => setRound((n) => n + 1), []) };
}

/** One button-press at a time, with what it said or why it failed. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const run = useCallback(async (work: () => Promise<string | void>) => {
    setBusy(true);
    setNote(null);
    try {
      const text = await work();
      if (text) setNote({ ok: true, text });
    } catch (e) {
      setNote({ ok: false, text: message(e) });
    } finally {
      setBusy(false);
    }
  }, []);
  const status = note && (
    <p role={note.ok ? "status" : "alert"} className={note.ok ? "note" : "diff-warning"}>
      {note.text}
    </p>
  );
  return { busy, run, status };
}

const cell = (value: unknown) =>
  value === null || value === undefined ? "–" : typeof value === "object" ? JSON.stringify(value) : String(value);

/** Lists as tables, records as name/value pairs, anything else as text. */
export function DataView({ data }: { data: unknown }) {
  if (data === null || data === undefined || data === "") return null;
  if (Array.isArray(data)) {
    if (data.length === 0) return <p className="muted">Nothing here yet.</p>;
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
