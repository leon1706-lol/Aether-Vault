"use client";

import { Folder, Menu, RefreshCw, Search, Server } from "lucide-react";
import type { HealthResponse } from "@/lib/api";
import { apiBase, isDesktop, isLite, serverApiBase } from "@/lib/config";
import { folderName } from "@/lib/recent";
import { navItem } from "@/lib/navigation";
import { useClientValue } from "@/hooks/useClientValue";
import { useLocalVault } from "@/hooks/useLocalVault";
import { AccountSwitcher } from "@/components/AccountSwitcher";

interface Props {
  health: HealthResponse | null;
  loading: boolean;
  onRefresh: () => void;
  projectName?: string | null;
  onClearProject?: () => void;
  title?: string;
  /** Navigation id of the screen, for the breadcrumb. */
  active?: string;
  onSearch?: () => void;
  onMenu?: () => void;
}

/** Which vault the screen is about: the local folder and the registry project stay two separate things. */
function VaultSelector({ projectName, onClearProject }: Pick<Props, "projectName" | "onClearProject">) {
  const vault = useLocalVault();
  return (
    <div className="vault-selector" aria-label="Current vault">
      {vault.repo && (
        <a className="vault-chip" href="/repo" title={vault.repo}>
          <Folder size={13} aria-hidden="true" />
          <span className="vault-kind">Local</span>
          <span className="vault-name">{folderName(vault.repo)}</span>
          {vault.branch && <code>{vault.branch}</code>}
        </a>
      )}
      {projectName && (
        <span className="vault-chip project-badge" title="Scoped to this registry project">
          <Server size={13} aria-hidden="true" />
          <span className="vault-kind">Registry</span>
          <span className="vault-name">{projectName}</span>
          <button type="button" className="project-badge-clear" onClick={onClearProject} aria-label="Clear project filter">
            ✕
          </button>
        </span>
      )}
      <a className="vault-switch" href="/vaults">{vault.repo || projectName ? "Switch" : "Choose a vault"}</a>
    </div>
  );
}

export function TopBar({
  health, loading, onRefresh, projectName, onClearProject, title = "Overview", active, onSearch, onMenu,
}: Props) {
  const isOnline = health?.status === "ok";
  const apiUrl = useClientValue(apiBase, serverApiBase());
  const desktop = useClientValue(isDesktop, false);
  // AV Lite works on folders; there is no server whose state it could show.
  const lite = useClientValue(isLite, false);
  const group = active ? navItem(active)?.group : undefined;

  return (
    <header className="top-bar">
      <div className="breadcrumbs">
        <button type="button" className="icon-btn menu-btn" onClick={onMenu} aria-label="Open navigation">
          <Menu size={16} />
        </button>
        {group && group !== "Bottom" && <span className="crumb">{group}</span>}
        <span className="top-bar-title">{title}</span>
      </div>

      <VaultSelector projectName={projectName} onClearProject={onClearProject} />

      <div className="top-bar-right">
        <button type="button" className="search-btn" onClick={onSearch} aria-label="Search screens and commands">
          <Search size={13} aria-hidden="true" />
          <span>Search</span>
          <kbd>Ctrl K</kbd>
        </button>

        {!lite && (
          <a className={`status-badge ${isOnline ? "online" : "offline"}`} href="/connect"
            title={`${apiUrl} — click to change or test the connection`}>
            <span className="status-dot" />
            <span>{loading ? "Connecting…" : isOnline ? `Server Online · v${health?.version ?? "?"}` : "Server Offline"}</span>
            <span className="server-url">{apiUrl}</span>
          </a>
        )}

        <button id="btn-refresh" type="button" className="icon-btn" onClick={onRefresh} title="Refresh (R)" aria-label="Refresh">
          <RefreshCw size={15} className={loading ? "spinning" : undefined} />
        </button>

        {desktop ? <AccountSwitcher /> : <a className="btn btn-ghost" href="/account">Account</a>}
      </div>
    </header>
  );
}
