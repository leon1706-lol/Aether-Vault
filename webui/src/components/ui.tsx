"use client";

// Small building blocks shared by the account, admin and command screens.
import { useCallback, useEffect, useState } from "react";
import { isDesktop, isLite, needsConnect } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";

export function Page({ title, children }: { title: string; children: React.ReactNode }) {
  // Before the first connection every link would only bounce back to the connect screen.
  const connectFirst = useClientValue(needsConnect, false);
  const desktop = useClientValue(isDesktop, false);
  const lite = useClientValue(isLite, false);
  return (
    <main className="screen">
      <header className="screen-head">
        <h1>{title}</h1>
        {connectFirst ? (
          <p className="muted">Connect to a registry first; the other screens open after that.</p>
        ) : (
          <nav>
            {/* Plain links: the desktop shell serves a static export, where client-side route changes can silently fail. */}
            {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
            {!lite && <a href="/">Dashboard</a>}
            {desktop && <a href="/repo">Repository</a>}
            <a href="/commands">Commands</a>
            <a href="/account">Account</a>
          </nav>
        )}
      </header>
      {children}
    </main>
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
