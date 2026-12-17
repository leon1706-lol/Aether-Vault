// A desktop shell and a registry made of plain functions.
import { vi } from "vitest";

export type Answers = Record<string, unknown | ((args: Record<string, unknown>) => unknown)>;

export function desktop(answers: Answers) {
  const invoke = vi.fn(async (command: string, args: Record<string, unknown> = {}) => {
    const answer = answers[command];
    return typeof answer === "function" ? (answer as (a: Record<string, unknown>) => unknown)(args) : answer;
  });
  window.__TAURI_INTERNALS__ = { invoke };
  return invoke;
}

export function browser() {
  delete window.__TAURI_INTERNALS__;
}

/** `"METHOD /path"` (query ignored unless listed) -> body, or `[status, body]`. */
export function registry(routes: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    const method = init.method ?? "GET";
    const found = routes[`${method} ${url.pathname}${url.search}`] ?? routes[`${method} ${url.pathname}`];
    const [status, body] = Array.isArray(found) && typeof found[0] === "number" ? found : [found === undefined ? 404 : 200, found ?? { detail: { error: "not_found" } }];
    return new Response(JSON.stringify(body), { status: status as number });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export const envelope = (data: unknown, ok = true, error: unknown = null) => ({
  code: ok ? 0 : 1,
  stdout: JSON.stringify({ ok, data, error }),
  stderr: "",
});
