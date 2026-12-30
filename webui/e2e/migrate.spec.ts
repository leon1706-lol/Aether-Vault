import { expect, test, type Page } from "@playwright/test";

// The Migrate screen against a fake desktop bridge: nothing is moved, no server or Docker needed.
type State = "filled" | "empty" | "failing";

async function open(page: Page, state: State) {
  await page.addInitScript((state) => {
    const plan = { id: "mig_1", source: { platform: "git", location: "C:/projects/vision" }, revisions: 128, files: 4210,
      bytes: 3 * 1024 ** 3, refs: ["heads/main", "tags/v1"], left_out: [], warnings: [], estimate: { seconds: [20, 60] } };
    const views = { tree: { "heads/main": { "data/": 4000, "train.py": 1 } }, graph: "graph TD\n  r0 --> r1", conflicts: [], impact: [] };
    const report = { id: "mig_1", state: "finalised", counts: { fully_preserved: 4210 }, commits: 128, bytes: 3 * 1024 ** 3,
      refs: {}, open: [], secrets: [], health: { score: 100, open: [] } };
    const found = state === "empty" ? [] : [
      { path: "C:/projects/vision", source: "git", bytes: 3 * 1024 ** 3, in_av: false },
      { path: "C:/Users/me/.ollama/models", source: "ollama", bytes: 8 * 1024 ** 3, in_av: false },
    ];
    (window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = {
      invoke: async (command: string, args: { argv?: string[] } = {}) => {
        if (command !== "av_run") return null;
        const argv = args.argv ?? [];
        const line = argv.join(" ");
        if (state === "failing")
          return { code: 1, stdout: JSON.stringify({ ok: false, data: null, error: { code: "validation", message: "no such folder" } }), stderr: "" };
        const data = line.includes("migrate scan") ? { found }
          : line.includes("--dry-run") ? { plan, into: "C:/projects/vision", views }
          : line.includes("migrate guided") ? report : {};
        return { code: 0, stdout: JSON.stringify({ ok: true, data, error: null }), stderr: "" };
      },
    };
    window.localStorage.setItem("av.onboarded", "1");
  }, state);
  await page.goto("/migrate");
}

const shot = async (page: Page, name: string) => {
  if (process.env.AV_E2E_SHOTS) await page.screenshot({ path: `${process.env.AV_E2E_SHOTS}/${name}.png`, fullPage: true });
};
const fits = (page: Page, width: number) =>
  expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);

test("a project is planned and moved by keyboard, on a narrow screen too, also with a light system setting", async ({ page }) => {
  await open(page, "filled");
  await page.getByLabel("Folder or address").fill("C:/projects/vision");
  await page.getByRole("button", { name: "Look" }).press("Enter");
  await expect(page.getByText("Plan: git")).toBeVisible();
  await shot(page, "migrate-plan-wide");
  await page.setViewportSize({ width: 390, height: 844 });
  await fits(page, 390);
  await shot(page, "migrate-plan-narrow");
  await page.getByRole("tab", { name: "Structure" }).press("Enter");
  await expect(page.getByText("data/ (4000 files)")).toBeVisible();
  await page.getByRole("tab", { name: "Dependencies" }).press("Enter");
  await fits(page, 390);
  await page.getByRole("button", { name: "Start" }).press("Enter");
  await expect(page.getByRole("button", { name: "Undo" })).toBeVisible();
  await fits(page, 390);
  await page.emulateMedia({ colorScheme: "light" });
  await shot(page, "migrate-done-narrow");  // the app has one theme: a light system setting keeps it dark
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.getByRole("button", { name: "Find on this computer" }).click();
  await expect(page.getByRole("list", { name: "Found on this computer" })).toBeVisible();
  await shot(page, "migrate-found-wide");
});

test("says so when nothing is found or a step fails", async ({ page }) => {
  await open(page, "empty");
  await page.getByRole("button", { name: "Find on this computer" }).click();
  await expect(page.getByText("Nothing found")).toBeVisible();
  await open(page, "failing");
  await page.getByLabel("Folder or address").fill("C:/nothing");
  await page.getByRole("button", { name: "Look" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "no such folder" })).toBeVisible();
  await shot(page, "migrate-failed");
});
