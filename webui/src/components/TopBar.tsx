"use client";

import type { HealthResponse } from "@/lib/api";
import { apiBase, isDesktop, serverApiBase } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { AccountSwitcher } from "@/components/AccountSwitcher";

interface Props {
  health: HealthResponse | null;
  loading: boolean;
  onRefresh: () => void;
  projectName?: string | null;
  onClearProject?: () => void;
  title?: string;
}

export function TopBar({ health, loading, onRefresh, projectName, onClearProject, title = "Dashboard" }: Props) {
  const isOnline = health?.status === "ok";
  const apiUrl = useClientValue(apiBase, serverApiBase());
  const desktop = useClientValue(isDesktop, false);

  return (
    <div className="top-bar">
      <span className="top-bar-title">{title}</span>

      <div className="top-bar-right">
        {projectName && (
          <span className="project-badge" title="Scoped to this project — click to clear">
            📁 {projectName}
            <button
              type="button"
              className="project-badge-clear"
              onClick={onClearProject}
              aria-label="Clear project filter"
            >
              ✕
            </button>
          </span>
        )}

        <a className="server-url" href="/connect" title="Registry address — click to change or test the connection">
          {apiUrl}
        </a>

        {desktop && <a className="btn btn-ghost" href="/commands">Commands</a>}
        <a className="btn btn-ghost" href="/account">Account</a>
        <AccountSwitcher />

        <div className={`status-badge ${isOnline ? "online" : "offline"}`}>
          <div className="status-dot" />
          {loading ? "Connecting…" : isOnline ? `Server Online · v${health?.version ?? "?"}` : "Server Offline"}
        </div>

        <button
          id="btn-refresh"
          className="btn btn-ghost"
          onClick={onRefresh}
          title="Refresh data"
          style={{ padding: "6px 12px" }}
        >
          <RefreshIcon loading={loading} />
          Refresh
        </button>
      </div>
    </div>
  );
}

function RefreshIcon({ loading }: { loading: boolean }) {
  return (
    <svg
      width="14" height="14"
      viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"
      style={{ flexShrink: 0, animation: loading ? "spin 0.8s linear infinite" : "none" }}
    >
      <polyline points="23 4 23 10 17 10" />
      <polyline points="1 20 1 14 7 14" />
      <path d="M3.51 9a9 9 0 0114.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0020.49 15" />
    </svg>
  );
}
