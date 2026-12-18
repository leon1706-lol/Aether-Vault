// Who is signed in. The access token lives in memory only; the refresh token is an HttpOnly cookie in a browser and
// an encrypted file (shared with the CLI) behind the desktop shell.
import { apiBase, isDesktop, setApiBase } from "@/lib/config";
import { invoke, listAccounts } from "@/lib/tauri";

/** Set while a browser holds a refresh cookie, so signed-out visitors cause no refresh requests. */
export const SESSION_FLAG_KEY = "av.session";
/** Same, for a session started from a registry token (a flag only; the token itself is never stored). */
export const HANDOFF_FLAG_KEY = "av.handoff";

let access: string | null = null;

export function sessionToken(): string | null {
  return access;
}

export function setSessionToken(token: string | null): void {
  access = token;
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, public detail: Record<string, unknown> = {}) {
    super(typeof detail.message === "string" ? detail.message : code.replaceAll("_", " "));
    this.name = "ApiError";
  }
}

interface Tokens {
  access_token: string;
  refresh_token?: string;
  expires_in: number;
  workspace?: string;
}

async function send(method: string, path: string, body?: unknown): Promise<Response> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (access) headers.Authorization = `Bearer ${access}`;
  // Only the sign-in routes need the cookie; other requests stay credential-free so any allowed origin works.
  const cookie = !isDesktop() && /\/api\/account\/(login|refresh|logout)$/.test(path);
  return fetch(`${apiBase()}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    ...(cookie ? { credentials: "include" as const } : {}),
  });
}

let restoring: Promise<boolean> | null = null;

/**
 * Signs in from what is stored: the desktop account file, or the browser's refresh cookie. Concurrent callers share one
 * attempt: a refresh token is single-use, so parallel panels that all got a 401 must not each spend it.
 */
export function restoreSession(): Promise<boolean> {
  restoring ??= restore().finally(() => {
    restoring = null;
  });
  return restoring;
}

async function restore(): Promise<boolean> {
  try {
    if (isDesktop()) {
      const active = (await listAccounts()).find((a) => a.active);
      if (!active || active.kind !== "server" || active.locked || !active.signed_in) return false;
      if (active.url) setApiBase(active.url);
      access = await invoke<string | null>("account_token", { name: active.name });
      return access !== null;
    }
    if (window.localStorage.getItem(HANDOFF_FLAG_KEY)) return await handoffRequest("/api/auth/handoff/refresh", {});
    if (!window.localStorage.getItem(SESSION_FLAG_KEY)) return false;
    const res = await send("POST", "/api/account/refresh", {});
    if (!res.ok) return false;
    access = ((await res.json()) as Tokens).access_token;
    return true;
  } catch {
    return false;
  }
}

async function handoffRequest(path: string, body: unknown, bearer?: string): Promise<boolean> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (bearer) headers.Authorization = `Bearer ${bearer}`;
  const res = await fetch(`${apiBase()}${path}`, { method: "POST", headers, body: JSON.stringify(body), credentials: "include" });
  if (!res.ok) {
    window.localStorage.removeItem(HANDOFF_FLAG_KEY);
    return false;
  }
  const data = (await res.json()) as { access_token?: string; code?: string };
  if (!data.access_token) return false;
  access = data.access_token;
  window.localStorage.setItem(HANDOFF_FLAG_KEY, "1");
  return true;
}

/** Trades a one-time code (from the `#handoff=` fragment `av webui` opens) for a session. */
export async function redeemHandoff(code: string): Promise<boolean> {
  try {
    return await handoffRequest("/api/auth/handoff/redeem", { code });
  } catch {
    return false;
  }
}

/** Signs in with a registry token typed by hand: the token is used once to get a code and is then forgotten. */
export async function signInWithToken(token: string): Promise<boolean> {
  try {
    const res = await fetch(`${apiBase()}/api/auth/handoff`, { method: "POST", headers: { Authorization: `Bearer ${token}` } });
    if (!res.ok) return false;
    const { code } = (await res.json()) as { code?: string };
    return code ? await redeemHandoff(code) : false;
  } catch {
    return false;
  }
}

/** A request against the registry; one retry after renewing an expired sign-in. */
export async function api<T = unknown>(method: string, path: string, body?: unknown): Promise<T> {
  let res = await send(method, path, body);
  if (res.status === 401 && !path.startsWith("/api/account/login") && (await restoreSession())) {
    res = await send(method, path, body);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail ?? data;
    const code = typeof detail === "string" ? detail : detail.error ?? `http_${res.status}`;
    throw new ApiError(res.status, code, typeof detail === "string" ? { message: detail } : detail);
  }
  return data as T;
}

/** Signs in; on the desktop the sign-in is stored as an account named `name`. */
export async function signIn(login: string, password: string, totp: string, name?: string): Promise<void> {
  const tokens = await api<Tokens>("POST", "/api/account/login", {
    login,
    password,
    ...(totp ? { totp } : {}),
    cookie: !isDesktop(),
  });
  access = tokens.access_token;
  if (isDesktop()) await storeAccount(name || login, login, tokens);
  else window.localStorage.setItem(SESSION_FLAG_KEY, "1");
}

export async function storeAccount(name: string, login: string, tokens: Tokens): Promise<void> {
  await invoke("account_add", {
    name,
    kind: "server",
    url: apiBase(),
    login,
    workspace: tokens.workspace ?? null,
    tokens: {
      access: tokens.access_token,
      refresh: tokens.refresh_token,
      expires_at: Date.now() / 1000 + tokens.expires_in,
    },
  });
}

export async function signOut(): Promise<void> {
  try {
    await api("POST", "/api/account/logout", {});
  } finally {
    access = null;
    window.localStorage.removeItem(SESSION_FLAG_KEY);
    window.localStorage.removeItem(HANDOFF_FLAG_KEY);
    if (isDesktop()) {
      const active = (await listAccounts()).find((a) => a.active);
      if (active) await invoke("account_sign_out", { name: active.name });
    }
  }
}
