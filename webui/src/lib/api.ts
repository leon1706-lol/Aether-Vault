// lib/api.ts — the request every screen's data goes through, sign-in, health and two formats

import { apiBase } from "@/lib/config";
import { restoreSession, sessionToken } from "@/lib/session";

// "Protected" mode support — see TokenGate.tsx and session.ts. The registry's long-lived token is never kept
// in the browser: it is traded once for a short-lived access token held in memory, plus an HttpOnly refresh cookie.

export class UnauthorizedError extends Error {
  constructor() {
    super("This registry is protected — a valid access token is required.");
    this.name = "UnauthorizedError";
  }
}

// Set once by TokenGate.tsx on mount — lets fetchJSON surface a 401 as "show the token entry
// screen" without every call site needing to know about it individually.
let onUnauthorized: (() => void) | null = null;

export function setUnauthorizedHandler(fn: (() => void) | null): void {
  onUnauthorized = fn;
}

export async function fetchJSON<T>(path: string, options?: RequestInit): Promise<T> {
  const send = () => {
    const token = sessionToken();
    const headers = new Headers(options?.headers);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    return fetch(`${apiBase()}${path}`, { next: { revalidate: 0 }, ...options, headers });
  };

  let res = await send();
  // After a reload the access token is gone from memory; renew it once before asking for one.
  if (res.status === 401 && (await restoreSession())) res = await send();
  if (res.status === 401) {
    onUnauthorized?.();
    throw new UnauthorizedError();
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}: ${res.statusText}`);
  return res.json() as Promise<T>;
}

export interface HealthResponse {
  status: "ok" | "error";
  version: string;
}

export async function fetchHealth(): Promise<HealthResponse> {
  return fetchJSON<HealthResponse>("/api/health");
}

export function formatBytes(bytes: number): string {
  if (bytes === 0) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`;
}

export function shortHash(hash: string): string {
  return hash.slice(0, 7);
}
