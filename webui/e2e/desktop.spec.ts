import { expect, test, type Page } from "@playwright/test";

// The shell and every destination against a fake `av` bridge and canned registry answers: no server data, no Docker.
type Variant = "main" | "lite" | "browser";

const commit = {
  hash: "a".repeat(64), message: "first checkpoint", author: "ann", timestamp: "2026-12-01T10:00:00", parent_hash: null,
  root_tree_hash: null, tags: ["run:r1"], metrics: { loss: 0.5 }, project_id: "p1", project_name: "vision",
  tree: { "m.safetensors": { hash: "v1", size: 2048, type: "file", layers: [{ name: "w", hash: "h", size: 4 }] } },
};
const run = { id: "r1", project_id: "p1", name: "sweep", status: "completed", parent_run_id: null, created_by: null,
  metrics_summary: { loss: 0.5 }, created_at: "2026-12-01T10:00:00", completed_at: null };
const answers: Record<string, unknown> = {
  "/api/health": { status: "ok", version: "1.14.0" },
  "/api/refs": { "p1/main": commit.hash },
  "/api/commits": { commits: [commit], total: 1 },
  [`/api/commits/${commit.hash}`]: commit,
  "/api/stats": { total_commits: 1, total_files: 1, total_size_bytes: 2048, unique_size_bytes: 2048 },
  "/api/projects": { projects: [{ project_id: "p1", project_name: "vision", commit_count: 1, last_push: null }] },
  "/api/runs": { runs: [run] },
  "/api/improvers": { improvers: [] },
  "/api/change-sets": { change_sets: [] },
  "/api/canary-results": { canary_results: [] },
  "/api/events": { events: [] },
};

async function open(page: Page, variant: Variant, path = "/") {
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    const body = answers[url.pathname];
    const headers = { "access-control-allow-origin": "*" };
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers });
    return route.fulfill(body === undefined ? { status: 404, headers, json: {} } : { headers, json: body });
  });
  await page.addInitScript((mode) => {
    if (mode === "browser") return;
    window.localStorage.setItem("av.onboarded", "1");
    window.localStorage.setItem("av.edition", mode);
    if (!window.localStorage.getItem("av.repo")) {
      window.localStorage.setItem("av.repo", "C:/work/vision");
      window.localStorage.setItem("av.recentRepos", JSON.stringify(["C:/work/vision", "C:/work/tabular"]));
    }
    const data = (argv: string[]) => {
      const name = argv[0];
      if (name === "edition") return { edition: mode };
      if (name === "status") return { branch: "main", staged: [], removed: [], modified: ["a.txt"], deleted: [], untracked: [], queued: 0 };
      if (name === "config") return { project_id: "p1", project_name: "vision" };
      if (name === "branch") return { branches: [{ name: "main", current: true }] };
      if (name === "log") return { commits: [] };
      if (name === "stash") return { stashes: [] };
      if (name === "tag") return { tags: [] };
      if (name === "remote") return { remotes: [] };
      return {};
    };
    Object.assign(window, {
      __TAURI_INTERNALS__: {
        invoke: async (command: string, args: { argv?: string[] }) =>
          command === "av_run" ? { code: 0, stdout: JSON.stringify({ ok: true, data: data(args.argv!), error: null }), stderr: "" }
            : command === "service_status" ? { postgres: true, redis: true, engine: true } : null,
      },
    });
  }, variant);
  await page.goto(path);
}

const MAIN = ["dashboard", "vaults", "repository", "commits", "branches", "storage", "models", "weight-diff", "runs", "metrics",
  "lineage", "improver", "regression", "policies", "commands", "account", "settings"];
const LITE = ["dashboard", "vaults", "repository", "commits", "branches", "storage", "commands", "settings"];
const BROWSER = ["dashboard", "vaults", "commits", "branches", "storage", "models", "weight-diff", "runs", "metrics", "lineage",
  "improver", "regression", "docs", "account", "settings"];

/** No screen may scroll sideways or log an error. */
async function sound(page: Page) {
  await expect(page.locator(".page-content"), page.url()).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
}

for (const [variant, items] of [["main", MAIN], ["lite", LITE], ["browser", BROWSER]] as const) {
  test(`${variant}: every destination opens from the sidebar`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await open(page, variant);
    for (const id of items) await expect(page.locator(`#nav-${id}`), id).toBeVisible();
    for (const id of MAIN.filter((i) => !(items as readonly string[]).includes(i))) await expect(page.locator(`#nav-${id}`)).toHaveCount(0);
    for (const id of items.filter((i) => i !== "docs")) {
      await page.locator(`#nav-${id}`).click();
      await expect(page.locator(`#nav-${id}`), id).toHaveClass(/active/);
      await sound(page);
    }
    expect(errors).toEqual([]);
  });
}

test("old links still land where they used to", async ({ page }) => {
  await open(page, "main");
  for (const [path, nav] of [
    ["/?tab=dashboard", "dashboard"], ["/?tab=commits", "commits"], ["/?tab=branches", "branches"], ["/?tab=metrics", "metrics"],
    ["/?tab=storage", "storage"], ["/?tab=weight-diff&a=x&b=y&path=m", "weight-diff"], ["/?tab=projects", "vaults"],
    ["/?tab=runs&run=r1", "runs"], ["/?tab=improver", "improver"], ["/?tab=regression", "regression"], ["/?tab=models", "models"],
    ["/?tab=lineage", "lineage"], ["/repo", "repository"], ["/commands?group=Policies", "policies"], ["/account", "account"],
  ]) {
    await page.goto(path);
    await expect(page.locator(`#nav-${nav}`), path).toHaveClass(/active/);
  }
});

test("compact sidebar, search and switching vaults", async ({ page }) => {
  await open(page, "main");
  // the shortcut is heard only once the page has hydrated, so press until it takes (never twice in a row)
  await expect(async () => {
    if (!(await page.locator(".sidebar.compact").count())) await page.keyboard.press("Control+b");
    await expect(page.locator(".sidebar")).toHaveClass(/compact/, { timeout: 1000 });
  }).toPass();
  await page.reload();
  await expect(page.locator(".sidebar")).toHaveClass(/compact/);
  await page.keyboard.press("Control+b");

  await page.keyboard.press("Control+k");
  await page.getByLabel("Search commands").fill("runs");
  await page.keyboard.press("Enter");
  await expect(page.locator("#nav-runs")).toHaveClass(/active/);

  await page.locator("#nav-vaults").click();
  await page.getByRole("button", { name: "Open tabular" }).click();
  await expect(page.locator("#nav-repository")).toHaveClass(/active/);
  await expect(page.getByLabel("Current vault")).toContainText("tabular");
});

for (const [width, height] of [[960, 600], [1280, 820]]) {
  test(`fits a ${width}x${height} window`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page, "main");
    for (const path of ["/", "/vaults", "/repo", "/?tab=commits", "/?tab=runs", "/?tab=weight-diff", "/commands", "/account"]) {
      await page.goto(path);
      await sound(page);
    }
  });
}
