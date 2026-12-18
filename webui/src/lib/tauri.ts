// The desktop shell's commands, without a dependency: Tauri injects `__TAURI_INTERNALS__` into its webview.
declare global {
  interface Window {
    __TAURI_INTERNALS__?: { invoke: (command: string, args?: Record<string, unknown>) => Promise<unknown> };
  }
}

export function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const bridge = typeof window === "undefined" ? undefined : window.__TAURI_INTERNALS__;
  if (!bridge) return Promise.reject(new Error("This needs the desktop app."));
  return bridge.invoke(command, args) as Promise<T>;
}

/** The native folder dialog; null when it was closed. */
export function pickFolder(): Promise<string | null> {
  return invoke<string | null>("plugin:dialog|open", { options: { directory: true, multiple: false } });
}

export interface Account {
  name: string;
  kind: "private" | "server";
  url: string | null;
  login: string | null;
  workspace: string | null;
  active: boolean;
  pin: boolean;
  stay_signed_in: boolean;
  locked: boolean;
  signed_in: boolean;
}

export const listAccounts = () => invoke<Account[]>("account_list");
