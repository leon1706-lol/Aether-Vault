// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { fetchLatestEventId } from "@/areas/runs/data";
import { ApiError, SESSION_FLAG_KEY, api, restoreSession, sessionToken, setSessionToken, signIn, signOut } from "../session";
import { invoke, listAccounts, pickFolder } from "../tauri";
import { browser, desktop, registry } from "../../components/__tests__/helpers";

const tokens = { access_token: "a1", refresh_token: "r1", expires_in: 900, workspace: "w" };

beforeEach(() => {
  window.localStorage.clear();
  setSessionToken(null);
  browser();
});
afterEach(() => vi.unstubAllGlobals());

describe("browser session", () => {
  it("does not ask for a refresh when nobody signed in here", async () => {
    const fetchMock = registry({});
    expect(await restoreSession()).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("signs in with a cookie, renews an expired token once and signs out", async () => {
    let calls = 0;
    const fetchMock = registry({ "POST /api/account/login": tokens });
    await signIn("ann", "secret", "123456");
    expect(sessionToken()).toBe("a1");
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: "include" });
    expect(window.localStorage.getItem(SESSION_FLAG_KEY)).toBe("1");

    const renewing = vi.fn(async (url: string) => {
      if (url.endsWith("/refresh")) return new Response(JSON.stringify({ access_token: "a2", expires_in: 900 }));
      return new Response(JSON.stringify(calls++ % 2 ? { events: [{ id: 7 }], ok: 1 } : {}), { status: calls % 2 ? 401 : 200 });
    });
    vi.stubGlobal("fetch", renewing);
    expect(await api("GET", "/api/x")).toMatchObject({ ok: 1 });
    expect(sessionToken()).toBe("a2");
    expect(await fetchLatestEventId()).toBe(7);

    registry({ "POST /api/account/logout": {} });
    await signOut();
    expect(sessionToken()).toBeNull();
    expect(window.localStorage.getItem(SESSION_FLAG_KEY)).toBeNull();
  });

  it("gives up quietly when the refresh is refused or the server is gone", async () => {
    window.localStorage.setItem(SESSION_FLAG_KEY, "1");
    registry({ "POST /api/account/refresh": [401, {}] });
    expect(await restoreSession()).toBe(false);
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    expect(await restoreSession()).toBe(false);
  });

  it("turns a refusal into an ApiError with the server's code", async () => {
    registry({
      "GET /api/a": [403, { detail: { error: "plan_required", message: "Upgrade." } }],
      "GET /api/b": [422, { detail: "bad value" }],
      "GET /api/c": [500, {}],
    });
    await expect(api("GET", "/api/a")).rejects.toMatchObject({ code: "plan_required", message: "Upgrade." });
    await expect(api("GET", "/api/b")).rejects.toMatchObject({ code: "bad value", message: "bad value" });
    await expect(api("GET", "/api/c")).rejects.toBeInstanceOf(ApiError);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("not json", { status: 502 })));
    await expect(api("GET", "/api/d")).rejects.toMatchObject({ code: "http_502" });
  });
});

describe("desktop session", () => {
  const account = { name: "ann", kind: "server", url: "http://reg:8000", active: true, locked: false, signed_in: true };

  it("takes the token of the active account from the shell", async () => {
    let list = [account];
    const calls = desktop({ account_list: () => list, account_token: "stored", account_add: null, account_sign_out: null });
    expect(await restoreSession()).toBe(true);
    expect(sessionToken()).toBe("stored");
    expect(window.localStorage.getItem("av.apiUrl")).toBe("http://reg:8000");
    for (const change of [{ locked: true }, { signed_in: false }, { kind: "private" }, { active: false }]) {
      list = [{ ...account, ...change }];
      expect(await restoreSession()).toBe(false);
    }
    list = [account];
    registry({ "POST /api/account/login": tokens, "POST /api/account/logout": {} });
    await signIn("ann@x.org", "secret", "");
    expect(calls).toHaveBeenCalledWith("account_add", expect.objectContaining({ name: "ann@x.org", kind: "server" }));
    await signOut();
    expect(calls).toHaveBeenCalledWith("account_sign_out", { name: "ann" });
    list = [];
    await signOut();
  });

  it("says when there is no shell", async () => {
    await expect(invoke("account_list")).rejects.toThrow("desktop app");
    desktop({ account_list: [], "plugin:dialog|open": "C:/repo" });
    expect(await listAccounts()).toEqual([]);
    expect(await pickFolder()).toBe("C:/repo");
  });
});

describe("shared restore", () => {
  it("lets parallel callers share one single-use refresh", async () => {
    window.localStorage.setItem(SESSION_FLAG_KEY, "1");
    const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ access_token: "tok" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const results = await Promise.all([restoreSession(), restoreSession(), restoreSession()]);
    expect(results).toEqual([true, true, true]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(await restoreSession()).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    window.localStorage.removeItem(SESSION_FLAG_KEY);
  });
});
