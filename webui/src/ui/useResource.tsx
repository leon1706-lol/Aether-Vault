"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { usePolling } from "@/hooks/usePolling";
import { UnauthorizedError } from "@/lib/api";
import { message } from "./format";

/** What a key can never be: nothing has been loaded yet. */
const NOTHING = "\u0000";

export interface ResourceOptions {
  /** Load only while true. */
  when?: boolean;
  /** Loads again when this changes, and counts as loading until the new answer is in. */
  key?: string;
  /** Loads again this often while the tab is visible. */
  every?: number;
}

/** One thing read from the registry or from `av`: loading, live, failed, empty or signed out. */
export function useResource<T>(load: () => Promise<T>, { when = true, key = "", every = 0 }: ResourceOptions = {}) {
  const [state, setState] = useState<{ data: T | null; error: string | null; signedOut: boolean; key: string }>(
    { data: null, error: null, signedOut: false, key: NOTHING }
  );
  const [round, setRound] = useState(0);
  const latest = useRef(load);
  const wanted = useRef(0);
  useEffect(() => {
    latest.current = load;
  });
  const once = useCallback(() => {
    const mine = ++wanted.current;
    return latest.current().then(
      (data) => {
        if (mine === wanted.current) setState({ data, error: null, signedOut: false, key });
        return true;
      },
      (e) => {
        const signedOut = e instanceof UnauthorizedError;
        if (mine === wanted.current) setState((old) => ({ ...old, error: message(e), signedOut, key }));
        return false;
      }
    );
  }, [key]);
  useEffect(() => {
    if (!when) return;
    void once();
    return () => {
      wanted.current += 1; // an answer still on the way is for an earlier question
    };
  }, [once, when, round]);
  usePolling(once, every, { enabled: when && every > 0, immediate: false });

  const loading = when && state.key !== key;
  const { data } = state;
  const error = loading ? null : state.error;
  return {
    data,
    error,
    loading,
    signedOut: !loading && state.signedOut,
    empty: !loading && !error && (data === null || (Array.isArray(data) && data.length === 0)),
    reload: useCallback(() => setRound((n) => n + 1), []),
  };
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
