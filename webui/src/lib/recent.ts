// The two things a person can be working in, each with its own storage key: a local folder and a registry project.
import { REPO_STORAGE_KEY } from "@/lib/cli";
import type { Project } from "@/areas/vault/data";

export const RECENT_STORAGE_KEY = "av.recentRepos";
export const PROJECT_STORAGE_KEY = "aether-vault:selected-project";
/** When each folder was last opened, for the Vaults list. */
export const OPENED_STORAGE_KEY = "av.openedRepos";

/** Fired when the current folder, or what is in it, may have changed; the header reads it again. */
export const VAULT_EVENT = "av:vault";
export const announceVault = () => window.dispatchEvent(new Event(VAULT_EVENT));

function read<T>(key: string, fallback: T, valid: (value: unknown) => boolean): T {
  try {
    const value = JSON.parse(window.localStorage.getItem(key) ?? "null");
    return valid(value) ? (value as T) : fallback;
  } catch {
    return fallback;
  }
}

export const recentRepos = () => read<string[]>(RECENT_STORAGE_KEY, [], Array.isArray);

export const openedAt = () =>
  read<Record<string, string>>(OPENED_STORAGE_KEY, {}, (v) => !!v && typeof v === "object");

/** Makes `path` the current folder and the newest of the ten remembered ones. */
export function rememberRepo(path: string): string[] {
  const list = [path, ...recentRepos().filter((f) => f !== path)].slice(0, 10);
  window.localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(list));
  window.localStorage.setItem(REPO_STORAGE_KEY, path);
  window.localStorage.setItem(OPENED_STORAGE_KEY, JSON.stringify({ ...openedAt(), [path]: new Date().toISOString() }));
  announceVault();
  return list;
}

/** Takes a folder off the list; nothing on disk changes. */
export function forgetRepo(path: string): string[] {
  const list = recentRepos().filter((f) => f !== path);
  window.localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(list));
  if (window.localStorage.getItem(REPO_STORAGE_KEY) === path) window.localStorage.removeItem(REPO_STORAGE_KEY);
  announceVault();
  return list;
}

export function storedProject(): Project | null {
  const project = read<Project | null>(PROJECT_STORAGE_KEY, null, (v) => !!v && typeof v === "object");
  if (!project) window.localStorage.removeItem(PROJECT_STORAGE_KEY);
  return project;
}

export function selectProject(project: Project | null): void {
  if (project) window.localStorage.setItem(PROJECT_STORAGE_KEY, JSON.stringify(project));
  else window.localStorage.removeItem(PROJECT_STORAGE_KEY);
}

/** The last part of a folder path, for both kinds of slashes. */
export const folderName = (path: string) => path.split(/[\\/]/).filter(Boolean).pop() ?? path;
