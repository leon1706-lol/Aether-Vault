// The Plugin Store: the desktop app asks `av`, the browser asks the registry, which only shows it.
import { fetchJSON } from "@/lib/api";
import { ask } from "@/areas/system/data";

export interface Version {
  version: string;
  sdk?: string;
  permissions?: Record<string, unknown>;
}

export interface Entry {
  id: string;
  name: string;
  title?: string;
  label: string;
  kind: string;
  description: string;
  publisher: string;
  license?: string;
  status?: string;
  reason?: string;
  included?: boolean;
  edition?: string;
  repository?: string;
  tested_with?: string[];
  versions?: Version[];
}

export interface Plugin extends Entry {
  /** "", "included", "installed" or "disabled"; always empty or "included" in the browser. */
  state: string;
  version: string;
}

export interface Store {
  plugins: Plugin[];
  note: string;
}

export const LABELS: Record<string, string> = { admin: "Admin · Verified", public: "Public", unlisted: "Not listed" };
export const CATEGORIES: Record<string, string> = {
  source: "Migration source", destination: "Export", storage: "Storage", framework: "Training", workflow: "Workflow",
};
export const TESTED: Record<string, string> = {
  real: "With the real tool or real files", server: "Against a real local server or emulator",
  live: "Against the public service", recorded: "With recorded answers, not with a live account",
  documented: "With files built after the documented format",
};

export async function loadStore(desktop: boolean): Promise<Store> {
  if (desktop) return ask<Store>(["plugin", "search"]);
  const index = await fetchStoreIndex();
  return {
    note: index.note,
    plugins: index.plugins.map((e) => ({
      ...e, state: e.included ? "included" : "", version: e.versions?.[e.versions.length - 1]?.version ?? "",
    })),
  };
}

/** What the table does not carry: the desktop app asks for the whole entry. */
export async function loadEntry(desktop: boolean, plugin: Plugin): Promise<Entry> {
  if (!desktop) return plugin;
  return (await ask<{ entry: Entry | null }>(["plugin", "info", plugin.id])).entry ?? plugin;
}

export const installCommand = (id: string) => `av plugin install ${id}`;

export const permissionList = (permissions: Record<string, unknown> | undefined) =>
  Object.entries(permissions ?? {})
    .filter(([, value]) => value && (!Array.isArray(value) || value.length))
    .map(([key, value]) => `${key.replaceAll("_", " ")}: ${Array.isArray(value) ? value.join(", ") : String(value)}`);

export interface StoreIndex {
  plugins: import("./store").Entry[];
  note: string;
}

export async function fetchStoreIndex(): Promise<StoreIndex> {
  return fetchJSON<StoreIndex>("/api/store/index");
}
