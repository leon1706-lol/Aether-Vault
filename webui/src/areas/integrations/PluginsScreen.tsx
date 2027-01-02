"use client";

import { useEffect, useState } from "react";
import { isDesktop } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { ask } from "@/areas/system/data";
import {
  CATEGORIES, LABELS, TESTED, installCommand, loadEntry, loadStore, permissionList, type Entry, type Plugin,
} from "./store";
import { DataTable } from "@/ui/DataTable";
import { Drawer } from "@/ui/Drawer";
import { Page } from "@/components/Page";
import { StatusPill } from "@/ui/StatusPill";
import { SubNav } from "@/ui/SubNav";
import { message } from "@/ui/format";
import { useAction, useResource } from "@/ui/useResource";
import { EmptyState, ErrorState } from "@/ui/States";

const VIEWS = [["all", "All"], ["admin", "Admin · Verified"], ["public", "Public"], ["installed", "Installed"]] as const;
type View = (typeof VIEWS)[number][0];

const title = (p: Entry) => p.title || p.name;

function Detail({ plugin, desktop, onClose, onChange }: {
  plugin: Plugin; desktop: boolean; onClose: () => void; onChange: () => void;
}) {
  const [entry, setEntry] = useState<Entry | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const action = useAction();

  useEffect(() => {
    let current = true;
    loadEntry(desktop, plugin).then(
      (found) => current && setEntry(found),
      (e) => current && setFailed(message(e)),
    );
    return () => {
      current = false;
    };
  }, [desktop, plugin]);

  const change = (verb: string, said: string) =>
    action.run(async () => {
      await ask(["plugin", verb, plugin.id, ...(verb === "install" || verb === "update" ? ["--yes"] : [])]);
      setConfirming(false);
      onChange();
      return said;
    });

  const latest = entry?.versions?.[entry.versions.length - 1];
  const permissions = permissionList(latest?.permissions);
  const installed = plugin.state === "installed" || plugin.state === "disabled";

  return (
    <Drawer title={title(plugin)} onClose={onClose}>
      <p>{plugin.description}</p>
      {failed && <ErrorState message={failed} />}
      {!entry && !failed && <EmptyState title="Loading…" />}
      {entry && (
        <dl className="data-list">
          <div><dt>Publisher</dt><dd>{entry.publisher} ({LABELS[plugin.label]})</dd></div>
          <div><dt>Licence</dt><dd>{entry.license || "–"}</dd></div>
          <div><dt>Edition</dt><dd>{entry.edition === "main" ? "AV Main" : "AV Lite and AV Main"}</dd></div>
          <div><dt>Version</dt><dd>{plugin.version || "–"}</dd></div>
          <div><dt>Tested</dt><dd>{(entry.tested_with ?? []).map((t) => TESTED[t] ?? t).join(", ") || "–"}</dd></div>
          {!entry.included && <div><dt>Permissions</dt><dd>{permissions.join("; ") || "none"}</dd></div>}
          {entry.repository && <div><dt>Source code</dt><dd><a href={entry.repository}>{entry.repository}</a></dd></div>}
        </dl>
      )}
      {entry?.status && entry.status !== "active" && <p className="diff-warning">{entry.status}: {entry.reason}</p>}
      {plugin.included && <p className="muted">Included with AV{plugin.edition === "main" ? " Main" : ""}.</p>}
      {!plugin.included && !desktop && (
        <p>Install it in a terminal or the desktop app: <code>{installCommand(plugin.id)}</code></p>
      )}
      {!plugin.included && desktop && entry && (
        <div className="button-row">
          {!installed && !confirming && (
            <button type="button" className="btn" disabled={plugin.status === "blocked"} onClick={() => setConfirming(true)}>
              Install
            </button>
          )}
          {installed && (
            <>
              <button type="button" className="btn" disabled={action.busy} onClick={() => change("update", "Updated.")}>Update</button>
              {plugin.state === "installed"
                ? <button type="button" className="btn" disabled={action.busy} onClick={() => change("disable", "Switched off.")}>Disable</button>
                : <button type="button" className="btn" disabled={action.busy} onClick={() => change("enable", "Switched on.")}>Enable</button>}
              <button type="button" className="btn" disabled={action.busy} onClick={() => change("rollback", "Rolled back.")}>Roll back</button>
              <button type="button" className="btn" disabled={action.busy} onClick={() => change("remove", "Removed.")}>Remove</button>
            </>
          )}
        </div>
      )}
      {confirming && (
        <div role="group" aria-label="Confirm installation">
          {plugin.label !== "admin" && <p className="diff-warning">This plugin is written by {plugin.publisher}, not by Aether-Vault.</p>}
          <p>It asks for: {permissions.join("; ") || "no permissions"}.</p>
          <div className="button-row">
            <button type="button" className="btn" disabled={action.busy} onClick={() => change("install", "Installed.")}>Install it</button>
            <button type="button" className="btn" disabled={action.busy} onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </div>
      )}
      {action.status}
    </Drawer>
  );
}

function Store({ desktop }: { desktop: boolean }) {
  const store = useResource(() => loadStore(desktop));
  const [view, setView] = useState<View>("all");
  const [kind, setKind] = useState("");
  const [selected, setSelected] = useState<string | null>(null);

  if (store.error) return <ErrorState message={store.error} onRetry={store.reload} />;
  if (!store.data) return <EmptyState title="Loading…" />;
  const { plugins, note } = store.data;
  const shown = plugins.filter((p) =>
    (view === "all" || (view === "installed" ? p.state === "installed" || p.state === "disabled" : p.label === view)) &&
    (!kind || p.kind === kind));
  const open = plugins.find((p) => p.id === selected);

  return (
    <>
      {note && <p className="diff-warning" role="status">{note}</p>}
      <SubNav label="Publisher" views={desktop ? VIEWS : VIEWS.slice(0, 3)} value={view} onChange={setView} />
      <label className="field">
        <span>Category</span>
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">All categories</option>
          {Object.entries(CATEGORIES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
      {shown.length ? (
        <DataTable label="Plugins" rows={shown} rowKey={(p) => p.id} selected={selected} onSelect={(p) => setSelected(p.id)}
          filter="Search plugins"
          columns={[
            { key: "name", label: "Plugin", value: title },
            { key: "label", label: "Publisher", value: (p) => LABELS[p.label] ?? p.label,
              render: (p) => <StatusPill tone={p.label === "admin" ? "accent" : "info"}>{LABELS[p.label] ?? p.label}</StatusPill> },
            { key: "kind", label: "Category", value: (p) => CATEGORIES[p.kind] ?? p.kind },
            { key: "state", label: "State", value: (p) => p.state || "not installed" },
          ]} />
      ) : (
        <EmptyState title={view === "installed" ? "No plugin is installed" : "No plugin matches"} />
      )}
      {open && <Detail key={`${open.id}-${open.state}`} plugin={open} desktop={desktop} onClose={() => setSelected(null)} onChange={store.reload} />}
    </>
  );
}

export default function PluginsPage() {
  const desktop = useClientValue<boolean | null>(isDesktop, null);
  return (
    <Page title="Plugin Store" nav="plugins" description="Migration sources, exports and training plugins.">
      {desktop === null ? <EmptyState title="Loading…" /> : <Store desktop={desktop} />}
    </Page>
  );
}
