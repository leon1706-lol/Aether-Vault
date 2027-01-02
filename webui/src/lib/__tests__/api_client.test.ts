// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as agents from "@/areas/agents/data";
import * as evaluation from "@/areas/evaluation/data";
import * as runs from "@/areas/runs/data";
import * as vault from "@/areas/vault/data";
import * as core from "../api";

const api = { ...agents, ...evaluation, ...runs, ...vault, ...core };

type Call = { url: string; init?: RequestInit };

let calls: Call[];
let responder: (url: string) => { status?: number; body?: unknown };

beforeEach(() => {
  calls = [];
  responder = () => ({ body: {} });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    const { status = 200, body = {} } = responder(url);
    return new Response(JSON.stringify(body), { status, statusText: status === 200 ? "OK" : "Nope" });
  }));
  window.localStorage.clear();
  api.setUnauthorizedHandler(null);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("token storage and auth handling", () => {
  it("sends the in-memory session token as a bearer header and nothing else", async () => {
    const session = await import("@/lib/session");
    session.setSessionToken("secret");
    await api.fetchHealth();
    expect(new Headers(calls[0].init?.headers).get("Authorization")).toBe("Bearer secret");
    session.setSessionToken(null);
    await api.fetchHealth();
    expect(new Headers(calls[1].init?.headers).get("Authorization")).toBeNull();
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("secret");
  });

  it("calls the unauthorized handler and throws UnauthorizedError on 401", async () => {
    const handler = vi.fn();
    api.setUnauthorizedHandler(handler);
    responder = () => ({ status: 401 });
    await expect(api.fetchStats()).rejects.toBeInstanceOf(api.UnauthorizedError);
    expect(handler).toHaveBeenCalledOnce();
    api.setUnauthorizedHandler(null);
    await expect(api.fetchStats()).rejects.toThrow("protected");
  });

  it("raises a readable error for any other failure status", async () => {
    responder = () => ({ status: 500 });
    await expect(api.fetchCommit("abc")).rejects.toThrow("HTTP 500: Nope");
  });
});

describe("fetchers build the right requests and unwrap the right fields", () => {
  it("projects, runs and run detail", async () => {
    responder = (url) => (url.includes("/api/projects") ? { body: { projects: [{ id: "p" }] } } : { body: { runs: [{ id: "r" }] } });
    expect(await api.fetchProjects()).toEqual([{ id: "p" }]);
    expect(await api.fetchRuns({ projectId: "p", status: "running", limit: 5 })).toEqual([{ id: "r" }]);
    expect(calls[1].url).toContain("project_id=p");
    expect(calls[1].url).toContain("status=running");
    expect(calls[1].url).toContain("limit=5");
    await api.fetchRuns();
    expect(calls[2].url).toContain("limit=50");
    responder = () => ({ body: {} });
    expect(await api.fetchProjects()).toEqual([]);
    expect(await api.fetchRuns()).toEqual([]);
    await api.fetchRun("a/b");
    expect(calls.at(-1)?.url).toContain("/api/runs/a%2Fb");
    await api.fetchRunSummary("r1");
    expect(calls.at(-1)?.url).toContain("/api/runs/r1/summary");
  });

  it("pages through run metrics until the cursor ends or maxPoints is reached", async () => {
    const pages: Record<string, unknown> = {
      first: { points: [{ hash: "a" }, { hash: "b" }], next_cursor: "c2" },
      c2: { points: [{ hash: "c" }], next_cursor: null },
    };
    responder = (url) => ({ body: url.includes("cursor=c2") ? pages.c2 : pages.first });
    const all = await api.fetchRunMetrics("r");
    expect(all.map((p) => p.hash)).toEqual(["a", "b", "c"]);
    const capped = await api.fetchRunMetrics("r", { pageLimit: 2, maxPoints: 2 });
    expect(capped).toHaveLength(2);
  });

  it("latest event id defaults to zero", async () => {
    responder = () => ({ body: { events: [{ id: 9 }] } });
    expect(await api.fetchLatestEventId()).toBe(9);
    responder = () => ({ body: { events: [] } });
    expect(await api.fetchLatestEventId()).toBe(0);
    responder = () => ({ body: {} });
    expect(await api.fetchLatestEventId()).toBe(0);
  });

  it("createRef PUTs the commit without encoding the namespaced ref", async () => {
    await api.createRef("proj/main", "h".repeat(64));
    expect(calls[0].url).toContain("/api/refs/proj/main");
    expect(calls[0].init?.method).toBe("PUT");
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({ commit_hash: "h".repeat(64) });
  });

  it("commit lists with and without a project, layers and paging", async () => {
    responder = () => ({ body: { commits: [{ hash: "x" }], total: 1, limit: 1, offset: 0, next_offset: null } });
    expect(await api.fetchCommits(10, "p q")).toEqual([{ hash: "x" }]);
    expect(calls[0].url).toContain("limit=10&project_id=p%20q");
    await api.fetchCommits();
    expect(calls[1].url).toContain("limit=40");
    expect(calls[1].url).not.toContain("project_id");
    await api.fetchCommitsWithLayers(5, "p");
    expect(calls[2].url).toContain("include_layers=true&project_id=p");
    await api.fetchCommitsWithLayers();
    expect(calls[3].url).toContain("limit=30");
    const page = await api.fetchCommitsPage(3, 6, "p");
    expect(page.total).toBe(1);
    expect(calls[4].url).toContain("limit=3&offset=6&project_id=p");
    await api.fetchCommitsPage();
    expect(calls[5].url).toContain("limit=40&offset=0");
    responder = () => ({ body: {} });
    expect(await api.fetchCommits()).toEqual([]);
    expect(await api.fetchCommitsWithLayers()).toEqual([]);
  });

  it("improver, change-set, canary and anomaly endpoints", async () => {
    responder = (url) => {
      if (url.includes("/lineage")) return { body: { lineage: [{ id: "v1" }] } };
      if (url.includes("/api/improvers")) return { body: { improvers: [{ id: "i" }] } };
      if (url.includes("change-sets")) return { body: { change_sets: [{ id: 1 }] } };
      if (url.includes("canary-results")) return { body: { canary_results: [{ id: 2 }] } };
      return { body: { events: [{ id: 3 }] } };
    };
    expect(await api.fetchImproverVersions({ projectId: "p", limit: 7 })).toEqual([{ id: "i" }]);
    expect(calls[0].url).toContain("limit=7");
    expect(calls[0].url).toContain("project_id=p");
    await api.fetchImproverVersions();
    expect(await api.fetchImproverLineage("a/b", 9)).toEqual([{ id: "v1" }]);
    expect(calls.at(-1)?.url).toContain("/api/improvers/a%2Fb/lineage?depth=9");
    await api.fetchImproverLineage("x");
    expect(await api.fetchChangeSets({ projectId: "p", status: "proposed" })).toEqual([{ id: 1 }]);
    expect(calls.at(-1)?.url).toContain("status=proposed");
    await api.fetchChangeSets();
    expect(await api.fetchCanaryResults({ projectId: "p", improverId: "i", limit: 2 })).toEqual([{ id: 2 }]);
    expect(calls.at(-1)?.url).toContain("improver_id=i");
    await api.fetchCanaryResults();
    expect(await api.fetchAnomalyEvents({ projectId: "p", since: 4, limit: 3 })).toEqual([{ id: 3 }]);
    expect(calls.at(-1)?.url).toContain("kinds=anomaly&since=4&limit=3&project_id=p");
    await api.fetchAnomalyEvents();
    responder = () => ({ body: {} });
    expect(await api.fetchImproverVersions()).toEqual([]);
    expect(await api.fetchImproverLineage("x")).toEqual([]);
    expect(await api.fetchChangeSets()).toEqual([]);
    expect(await api.fetchCanaryResults()).toEqual([]);
    expect(await api.fetchAnomalyEvents()).toEqual([]);
  });
});

describe("fetchDashboardData", () => {
  it("combines the four sources", async () => {
    responder = (url) => {
      if (url.includes("/api/health")) return { body: { status: "ok" } };
      if (url.includes("/api/refs")) return { body: { "p/main": "h" } };
      if (url.includes("/api/stats")) return { body: { total_objects: 1 } };
      return { body: { commits: [{ hash: "c" }] } };
    };
    const data = await api.fetchDashboardData("p");
    expect(data.error).toBeNull();
    expect(data.commits).toEqual([{ hash: "c" }]);
    expect(data.refs).toEqual({ "p/main": "h" });
  });

  it("records each failing source but still returns what worked", async () => {
    responder = (url) => (url.includes("/api/health") ? { body: { status: "ok" } } : { status: 503 });
    const data = await api.fetchDashboardData();
    expect(data.health).toEqual({ status: "ok" });
    expect(data.refs).toEqual({});
    expect(data.stats).toBeNull();
    expect(data.commits).toEqual([]);
    expect(data.error).toContain("refs: HTTP 503");
    expect(data.error).toContain("stats: HTTP 503");
    expect(data.error).toContain("commits: HTTP 503");
  });

  it("reports non-Error rejections as text", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => {
      throw "boom";
    }));
    const data = await api.fetchDashboardData();
    expect(data.error).toContain("health: boom");
  });
});
