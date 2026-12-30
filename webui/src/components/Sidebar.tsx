"use client";

import Image from "next/image";
import { useEffect, useState } from "react";
import {
  Activity, BookOpen, Boxes, ChevronDown, CircleUser, Database, FolderGit2, GitBranch, GitCommitHorizontal, GitCompare,
  HardDrive, Import, LayoutDashboard, PanelLeftClose, PanelLeftOpen, Play, Scale, Settings, ShieldAlert, ShieldCheck, Terminal,
  TriangleAlert, Vault, Waypoints, Wrench, type LucideIcon, Puzzle,
} from "lucide-react";
// Imported, not linked by path: the file name carries a hash, so a new logo is never served from an old cache.
import logo from "../../public/logo.png";
import { api, restoreSession } from "@/lib/session";
import { apiBase, isDesktop, isLite } from "@/lib/config";
import { BOTTOM, navFor, type NavItem } from "@/lib/navigation";
import { invoke } from "@/lib/tauri";
import { useClientValue } from "@/hooks/useClientValue";

export const SIDEBAR_STORAGE_KEY = "av.sidebar";

const ICONS: Record<string, LucideIcon> = {
  dashboard: LayoutDashboard, migrate: Import, plugins: Puzzle, vaults: Vault, driver: HardDrive, repository: FolderGit2, commits: GitCommitHorizontal, branches: GitBranch,
  storage: Database, models: Boxes, "weight-diff": GitCompare, runs: Play, metrics: Activity, lineage: Waypoints,
  improver: Wrench, regression: TriangleAlert, policies: Scale, commands: Terminal, docs: BookOpen,
  account: CircleUser, settings: Settings, admin: ShieldCheck,
};

export interface SidebarState {
  compact: boolean;
  closed: string[];
}

export function sidebarState(): SidebarState {
  try {
    const saved = JSON.parse(window.localStorage.getItem(SIDEBAR_STORAGE_KEY) ?? "null");
    if (saved && Array.isArray(saved.closed)) return { compact: saved.compact === true, closed: saved.closed };
  } catch {
    // a broken preference is the same as none
  }
  // Narrow windows start compact.
  return { compact: window.innerWidth < 1100 && window.innerWidth > 720, closed: [] };
}

/** True once the server says this signed-in account has a platform role. */
function useAdmin(): boolean {
  const [admin, setAdmin] = useState(false);
  useEffect(() => {
    let current = true;
    (async () => {
      try {
        if (!(await restoreSession())) return;
        const me = await api<{ platform_role: string | null }>("GET", "/api/account/me");
        if (current && me?.platform_role) setAdmin(true);
      } catch {
        // signed out or no accounts on this server: no admin entry
      }
    })();
    return () => {
      current = false;
    };
  }, []);
  return admin;
}

interface Props {
  active: string;
  /** Given by the dashboard route, which switches its own tabs without a page load. */
  onSelect?: (tab: string) => void;
  state: SidebarState;
  onChange: (state: SidebarState) => void;
  /** Open as a drawer on a narrow screen. */
  open?: boolean;
}

export function Sidebar({ active, onSelect, state, onChange, open = false }: Props) {
  const desktop = useClientValue(isDesktop, false);
  const lite = useClientValue(isLite, false);
  const admin = useAdmin();
  const items = navFor({ desktop, lite, admin });
  const groups = [...new Set(items.filter((i) => i.group !== BOTTOM).map((i) => i.group))];
  const { compact, closed } = state;

  function follow(event: React.MouseEvent, item: NavItem) {
    if (item.id === "docs") {
      event.preventDefault();
      const url = `${apiBase()}/docs`;
      // A desktop webview ignores window.open; hand the address to the system browser instead.
      if (isDesktop()) void invoke("open_external", { url });
      else window.open(url, "_blank");
    } else if (item.tab && onSelect) {
      event.preventDefault();
      onSelect(item.tab);
    }
  }

  const link = (item: NavItem) => {
    const Icon = ICONS[item.id];
    return (
      <a key={item.id} id={`nav-${item.id}`} href={item.href} title={compact ? item.label : undefined}
        aria-current={active === item.id ? "page" : undefined}
        className={`nav-item${active === item.id ? " active" : ""}`} onClick={(e) => follow(e, item)}>
        <Icon className="nav-icon" size={16} strokeWidth={1.7} aria-hidden="true" />
        <span className="nav-label">{item.label}</span>
        {item.id === "admin" && <ShieldAlert className="nav-mark" size={12} aria-hidden="true" />}
      </a>
    );
  };

  const toggle = (group: string) =>
    onChange({ compact, closed: closed.includes(group) ? closed.filter((g) => g !== group) : [...closed, group] });

  return (
    <aside className={`sidebar${compact ? " compact" : ""}${open ? " open" : ""}`}>
      <div className="sidebar-logo">
        <Image src={logo} alt="Aether-Vault" width={28} height={28} priority />
        <span className="wordmark" aria-hidden="true">
          <svg viewBox="0 0 10 10"><path fill="currentColor" d="M0 10 3.9 0h2.2L10 10H8.1L5 2 1.9 10Z" /></svg>
          ETHER VAULT
        </span>
      </div>

      <nav className="sidebar-nav" aria-label="Application">
        {groups.map((group) => {
          // A compact sidebar has no headings, so nothing may stay folded away in it.
          const hidden = !compact && closed.includes(group);
          return (
            <div key={group} className="nav-group">
              <button type="button" className="nav-section-label" aria-expanded={!hidden} onClick={() => toggle(group)}>
                {group}
                <ChevronDown size={12} aria-hidden="true" />
              </button>
              {!hidden && items.filter((i) => i.group === group).map(link)}
            </div>
          );
        })}
      </nav>

      <div className="sidebar-foot">
        {items.filter((i) => i.group === BOTTOM).map(link)}
        <button type="button" className="nav-item" onClick={() => onChange({ compact: !compact, closed })}
          title="Collapse or expand (Ctrl+B)" aria-label={compact ? "Expand sidebar" : "Collapse sidebar"}>
          {compact ? <PanelLeftOpen className="nav-icon" size={16} /> : <PanelLeftClose className="nav-icon" size={16} />}
          <span className="nav-label">Collapse</span>
        </button>
      </div>
    </aside>
  );
}
