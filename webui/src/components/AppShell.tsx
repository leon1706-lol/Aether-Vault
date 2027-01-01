"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchHealth, type HealthResponse } from "@/lib/api";
import { type Project } from "@/areas/vault/data";
import { useClientValue } from "@/hooks/useClientValue";
import { selectProject, storedProject } from "@/lib/recent";
import { Sidebar, SIDEBAR_STORAGE_KEY, sidebarState, type SidebarState } from "@/components/Sidebar";
import { TopBar } from "@/components/TopBar";

export const PALETTE_EVENT = "av:palette";
/** A screen that can reload its own data cancels this; otherwise Refresh reloads the page. */
export const REFRESH_EVENT = "av:refresh";

const SHORTCUTS: [string, string][] = [
  ["Ctrl K", "Search screens, vaults and commands"],
  ["Ctrl B", "Collapse or expand the sidebar"],
  ["Ctrl Enter", "Commit, on the Changes view"],
  ["R", "Refresh"],
  ["↑ ↓ Enter", "Move through a table and open a row"],
  ["Esc", "Close a panel"],
  ["?", "This list"],
];

export function ShortcutList() {
  return (
    <dl className="shortcuts">
      {SHORTCUTS.map(([keys, what]) => (
        <div key={keys}>
          <dt><kbd>{keys}</kbd></dt>
          <dd>{what}</dd>
        </div>
      ))}
    </dl>
  );
}

const typing = (target: EventTarget | null) =>
  target instanceof HTMLElement && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable);

export interface ShellProps {
  active: string;
  title: string;
  children: React.ReactNode;
  onSelectTab?: (tab: string) => void;
  /** The dashboard route passes what it polls; other screens let the shell ask for itself. */
  health?: HealthResponse | null;
  loading?: boolean;
  onRefresh?: () => void;
  project?: Project | null;
  onClearProject?: () => void;
  /** No sidebar or header; null while the browser has not said yet. */
  bare?: boolean | null;
}

/** The one frame of every screen: sidebar, header with the current vault, content. */
export function AppShell(props: ShellProps) {
  const own = props.onRefresh === undefined;
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [checking, setChecking] = useState(own);
  const [project, setProject] = useState<Project | null>(null);
  const saved = useClientValue<SidebarState>(sidebarState, { compact: false, closed: [] });
  const [changed, setChanged] = useState<SidebarState | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [help, setHelp] = useState(false);
  const state = changed ?? saved;
  const { onRefresh } = props;

  const change = useCallback((next: SidebarState) => {
    setChanged(next);
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, JSON.stringify(next));
  }, []);

  // An answer that arrives after the shell is gone is dropped.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const check = useCallback(() => {
    setChecking(true);
    const answered = (next: HealthResponse | null) => {
      if (!alive.current) return;
      setHealth(next);
      setChecking(false);
    };
    fetchHealth().then(answered, () => answered(null));
  }, []);

  const bare = props.bare ?? false;
  const ready = own && props.bare !== true && props.bare !== null;
  useEffect(() => {
    if (!ready) return;
    setProject(storedProject());
    check();
  }, [ready, check]);

  const refresh = useCallback(() => {
    if (onRefresh) return onRefresh();
    // Reloading would lose what is typed, so a screen that can do better goes first.
    if (!window.dispatchEvent(new Event(REFRESH_EVENT, { cancelable: true }))) return check();
    window.location.reload();
  }, [onRefresh, check]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        change({ ...state, compact: !state.compact });
      } else if (e.key === "Escape") {
        setHelp(false);
        setDrawer(false);
      } else if (!e.ctrlKey && !e.metaKey && !e.altKey && !typing(e.target)) {
        if (e.key === "?") setHelp(true);
        else if (e.key === "r") refresh();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [state, change, refresh]);

  const shown = own ? project : props.project;
  const clear = () => {
    if (props.onClearProject) return props.onClearProject();
    selectProject(null);
    setProject(null);
  };

  // One tree with and without the frame, so switching never remounts the screen and loses what was typed.
  return (
    <div className="app-shell">
      {!bare && <Sidebar active={props.active} onSelect={props.onSelectTab} state={state} onChange={change} open={drawer} />}
      {drawer && <button type="button" className="scrim" aria-label="Close navigation" onClick={() => setDrawer(false)} />}
      <div className="main-content">
        {!bare && (
          <TopBar
            active={props.active}
            title={props.title}
            health={own ? health : props.health ?? null}
            loading={own ? checking : !!props.loading}
            onRefresh={refresh}
            projectName={shown?.project_name ?? null}
            onClearProject={clear}
            onSearch={() => window.dispatchEvent(new Event(PALETTE_EVENT))}
            onMenu={() => setDrawer(true)}
          />
        )}
        <main className={bare ? "bare" : "page-content"}>{props.children}</main>
      </div>
      {help && (
        <div className="overlay" role="dialog" aria-label="Keyboard shortcuts">
          <div className="card palette">
            <h2 className="card-title">Keyboard shortcuts</h2>
            <ShortcutList />
            <button type="button" className="btn btn-ghost" onClick={() => setHelp(false)}>Close</button>
          </div>
        </div>
      )}
    </div>
  );
}
