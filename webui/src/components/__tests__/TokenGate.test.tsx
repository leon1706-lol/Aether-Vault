import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TokenGate } from "../TokenGate";
import * as apiModule from "@/lib/api";
import * as session from "@/lib/session";

// The 401 path is exercised for real: global fetch answers 401 and a real fetchJSON-backed call reports it.
const reloadSpy = vi.fn();
const realLocation = window.location;
// Live view of the real location with only `reload` replaced (jsdom cannot navigate).
const locationProxy = new Proxy({} as Location, {
  get(_target, prop) {
    if (prop === "reload") return reloadSpy;
    const value = Reflect.get(realLocation, prop);
    return typeof value === "function" ? value.bind(realLocation) : value;
  },
});

beforeEach(() => {
  window.localStorage.clear();
  session.setSessionToken(null);
  window.history.replaceState({}, "", "/");
  reloadSpy.mockReset();
  Object.defineProperty(window, "location", { configurable: true, value: locationProxy });
});

afterEach(() => {
  vi.restoreAllMocks();
});

function gate() {
  return render(
    <TokenGate>
      <div>content</div>
    </TokenGate>
  );
}

async function promptShown() {
  vi.spyOn(global, "fetch").mockResolvedValueOnce(new Response(null, { status: 401 }));
  await expect(apiModule.fetchHealth()).rejects.toThrow(apiModule.UnauthorizedError);
  vi.mocked(global.fetch).mockClear();
  await waitFor(() => expect(screen.getByText("This registry is protected")).toBeInTheDocument());
}

describe("TokenGate", () => {
  it("renders children normally when nothing is protected", () => {
    gate();
    expect(screen.getByText("content")).toBeInTheDocument();
    expect(screen.queryByText("This registry is protected")).not.toBeInTheDocument();
  });

  it("redeems a #handoff code, removes it from the address bar, and reloads with a session", async () => {
    window.history.replaceState({}, "", "/#handoff=one-time-code");
    const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ access_token: "avh_abc" }), { status: 200 })
    );
    gate();
    expect(window.location.hash).toBe("");
    await waitFor(() => expect(reloadSpy).toHaveBeenCalledTimes(1));
    const [url, init] = fetchSpy.mock.calls[0];
    expect(String(url)).toContain("/api/auth/handoff/redeem");
    expect(JSON.parse(String(init?.body))).toEqual({ code: "one-time-code" });
    expect(init?.credentials).toBe("include");
    expect(session.sessionToken()).toBe("avh_abc");
    expect(window.localStorage.getItem(session.HANDOFF_FLAG_KEY)).toBe("1");
  });

  it("keeps unrelated hash parts when it removes the code", () => {
    window.history.replaceState({}, "", "/#tab=models&handoff=c1");
    vi.spyOn(global, "fetch").mockResolvedValue(new Response("{}", { status: 401 }));
    gate();
    expect(window.location.hash).toBe("#tab=models");
  });

  it("shows the prompt with a message when the code was already used", async () => {
    window.history.replaceState({}, "", "/#handoff=stale");
    vi.spyOn(global, "fetch").mockResolvedValue(new Response("{}", { status: 401 }));
    gate();
    await waitFor(() => expect(screen.getByText("This registry is protected")).toBeInTheDocument());
    expect(screen.getByText(/sign-in link has expired/)).toBeInTheDocument();
    expect(reloadSpy).not.toHaveBeenCalled();
  });

  it("never stores or uses a token from an old ?av_token= link, and cleans it from the URL", async () => {
    window.history.replaceState({}, "", "/?av_token=old-long-lived-secret");
    const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValue(new Response("{}", { status: 200 }));
    gate();
    expect(window.location.search).toBe("");
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("old-long-lived-secret");
    expect(session.sessionToken()).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("shows the manual entry prompt when a 401 is reported", async () => {
    gate();
    await promptShown();
  });

  it("rejects an empty submit without calling the registry", async () => {
    const user = userEvent.setup();
    gate();
    await promptShown();
    const fetchSpy = vi.spyOn(global, "fetch");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(document.querySelector(".diff-warning")).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("trades a typed token for a session and never stores the token", async () => {
    const user = userEvent.setup();
    gate();
    await promptShown();
    const fetchSpy = vi
      .spyOn(global, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify({ code: "c9" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ access_token: "avh_z" }), { status: 200 }));
    await user.type(screen.getByPlaceholderText("Access token"), "my-new-token");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(reloadSpy).toHaveBeenCalledTimes(1));
    expect(new Headers(fetchSpy.mock.calls[0][1]?.headers).get("Authorization")).toBe("Bearer my-new-token");
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("my-new-token");
    expect(session.sessionToken()).toBe("avh_z");
  });

  it("says so when the registry rejects the typed token", async () => {
    const user = userEvent.setup();
    gate();
    await promptShown();
    vi.spyOn(global, "fetch").mockResolvedValueOnce(new Response("{}", { status: 401 }));
    await user.type(screen.getByPlaceholderText("Access token"), "wrong");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(screen.getByText("The registry did not accept that token.")).toBeInTheDocument());
    expect(reloadSpy).not.toHaveBeenCalled();
  });
});

describe("handoff session helpers", () => {
  it("restores a handoff session from the refresh cookie after a reload", async () => {
    window.localStorage.setItem(session.HANDOFF_FLAG_KEY, "1");
    const fetchSpy = vi.spyOn(global, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ access_token: "avh_r" }), { status: 200 })
    );
    expect(await session.restoreSession()).toBe(true);
    expect(String(fetchSpy.mock.calls[0][0])).toContain("/api/auth/handoff/refresh");
    expect(session.sessionToken()).toBe("avh_r");
  });

  it("forgets the flag when the refresh cookie is refused or the answer has no token", async () => {
    window.localStorage.setItem(session.HANDOFF_FLAG_KEY, "1");
    vi.spyOn(global, "fetch").mockResolvedValueOnce(new Response("{}", { status: 401 }));
    expect(await session.restoreSession()).toBe(false);
    expect(window.localStorage.getItem(session.HANDOFF_FLAG_KEY)).toBeNull();
    window.localStorage.setItem(session.HANDOFF_FLAG_KEY, "1");
    vi.spyOn(global, "fetch").mockResolvedValueOnce(new Response("{}", { status: 200 }));
    expect(await session.restoreSession()).toBe(false);
  });

  it("treats network errors and a missing code as a failed sign-in", async () => {
    vi.spyOn(global, "fetch").mockRejectedValueOnce(new Error("offline"));
    expect(await session.redeemHandoff("x")).toBe(false);
    vi.spyOn(global, "fetch").mockRejectedValueOnce(new Error("offline"));
    expect(await session.signInWithToken("t")).toBe(false);
    vi.spyOn(global, "fetch").mockResolvedValueOnce(new Response("{}", { status: 200 }));
    expect(await session.signInWithToken("t")).toBe(false);
  });

  it("signs out of a handoff session", async () => {
    window.localStorage.setItem(session.HANDOFF_FLAG_KEY, "1");
    vi.spyOn(global, "fetch").mockResolvedValue(new Response("{}", { status: 200 }));
    await session.signOut();
    expect(window.localStorage.getItem(session.HANDOFF_FLAG_KEY)).toBeNull();
  });
});
