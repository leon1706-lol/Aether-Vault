// The registry URL is a runtime choice (the desktop app lets the user set it), so it is resolved on every call:
// an injected config object, then the saved choice, then the build-time default.
export const API_URL_STORAGE_KEY = "av.apiUrl";
const DEFAULT_API_URL = "http://localhost:8000";

declare global {
  interface Window {
    __AV_CONFIG__?: { apiUrl?: string };
  }
}

/** What the server render uses: no browser state, so it never differs from the first client render. */
export function serverApiBase(): string {
  return process.env.NEXT_PUBLIC_API_URL || DEFAULT_API_URL;
}

export function apiBase(): string {
  if (typeof window !== "undefined") {
    const injected = window.__AV_CONFIG__?.apiUrl;
    if (injected) return injected.replace(/\/+$/, "");
    const saved = window.localStorage.getItem(API_URL_STORAGE_KEY);
    if (saved) return saved.replace(/\/+$/, "");
  }
  return serverApiBase();
}

export function setApiBase(url: string): void {
  window.localStorage.setItem(API_URL_STORAGE_KEY, url.trim().replace(/\/+$/, ""));
}

export function isDesktop(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

// Its own flag: a registry address saved by an older build must not skip the first-start screen.
export const ONBOARDED_STORAGE_KEY = "av.onboarded";

export function setOnboarded(): void {
  window.localStorage.setItem(ONBOARDED_STORAGE_KEY, "1");
}

/** What `av edition` said last; the desktop app asks at every start. */
export const EDITION_STORAGE_KEY = "av.edition";

export const isLite = () => isDesktop() && window.localStorage.getItem(EDITION_STORAGE_KEY) === "lite";

export function needsConnect(): boolean {
  // AV Lite works on local folders: there is no registry to connect to first.
  return isDesktop() && !isLite() && !window.localStorage.getItem(ONBOARDED_STORAGE_KEY);
}
