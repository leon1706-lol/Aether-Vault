// Who is signed in. The access token lives in memory only; the refresh token is an HttpOnly cookie in a browser and
// an encrypted file (shared with the CLI) behind the desktop shell.
import { apiBase, isDesktop, setApiBase } from "@/lib/config";
import { invoke, listAccounts } from "@/lib/tauri";

/** Set while a browser holds a refresh cookie, so signed-out visitors cause no refresh requests. */
export const SESSION_FLAG_KEY = "av.session";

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

/** Signs in from what is stored: the desktop account file, or the browser's refresh cookie. */
export async function restoreSession(): Promise<boolean> {
  try {
    if (isDesktop()) {
      const active = (await listAccounts()).find((a) => a.active);
      if (!active || active.kind !== "server" || active.locked || !active.signed_in) return false;
      if (active.url) setApiBase(active.url);
      access = await invoke<string | null>("account_token", { name: active.name });
      return access !== null;
    }
    if (!window.localStorage.getItem(SESSION_FLAG_KEY)) return false;
    const res = await send("POST", "/api/account/refresh", {});
    if (!res.ok) return false;
    access = ((await res.json()) as Tokens).access_token;
    return true;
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
    if (isDesktop()) {
      const active = (await listAccounts()).find((a) => a.active);
      if (active) await invoke("account_sign_out", { name: active.name });
    }
  }
}
