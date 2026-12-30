// The desktop shell's commands, without a dependency: Tauri injects `__TAURI_INTERNALS__` into its webview.
declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: (command: string, args?: Record<string, unknown>) => Promise<unknown>;
      transformCallback?: (callback: (event: { payload: unknown }) => void) => number;
    };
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

/** The native file dialog; null when it was closed. */
export function pickFile(): Promise<string | null> {
  return invoke<string | null>("plugin:dialog|open", { options: { directory: false, multiple: false } });
}

/** Calls `dropped` with the first path of what is dragged onto the window; returns the way to stop listening. */
export function onDrop(dropped: (path: string) => void): () => void {
  const bridge = typeof window === "undefined" ? undefined : window.__TAURI_INTERNALS__;
  if (!bridge?.transformCallback) return () => undefined;
  const event = "tauri://drag-drop";
  const handler = bridge.transformCallback((found) => {
    const path = (found.payload as { paths?: string[] }).paths?.[0];
    if (path) dropped(path);
  });
  const id = invoke<number>("plugin:event|listen", { event, target: { kind: "Any" }, handler }).catch(() => null);
  return () => void id.then((eventId) => eventId !== null && invoke("plugin:event|unlisten", { event, eventId }));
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
