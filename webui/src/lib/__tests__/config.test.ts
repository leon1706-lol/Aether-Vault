// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";

import { API_URL_STORAGE_KEY, apiBase, isDesktop, needsConnect, setApiBase, setOnboarded } from "../config";

afterEach(() => {
  window.localStorage.clear();
  delete window.__AV_CONFIG__;
  delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
  vi.unstubAllEnvs();
});

describe("apiBase", () => {
  it("prefers the injected config, then the saved URL, then the build default", () => {
    expect(apiBase()).toBe("http://localhost:8000");
    vi.stubEnv("NEXT_PUBLIC_API_URL", "http://built:9");
    expect(apiBase()).toBe("http://built:9");
    setApiBase(" http://saved:1/// ");
    expect(window.localStorage.getItem(API_URL_STORAGE_KEY)).toBe("http://saved:1");
    expect(apiBase()).toBe("http://saved:1");
    window.__AV_CONFIG__ = { apiUrl: "http://injected:2/" };
    expect(apiBase()).toBe("http://injected:2");
  });

  it("falls back to the default when there is no window", () => {
    vi.stubGlobal("window", undefined);
    expect(apiBase()).toBe("http://localhost:8000");
    expect(isDesktop()).toBe(false);
    vi.unstubAllGlobals();
  });
});

describe("desktop detection", () => {
  it("asks for a connection only in the desktop app and only until a URL is saved", () => {
    expect(isDesktop()).toBe(false);
    expect(needsConnect()).toBe(false);
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    expect(isDesktop()).toBe(true);
    expect(needsConnect()).toBe(true);
    setApiBase("http://x"); // saved by an older build: the first-start screen must still show
    expect(needsConnect()).toBe(true);
    setOnboarded();
    expect(needsConnect()).toBe(false);
  });
});
