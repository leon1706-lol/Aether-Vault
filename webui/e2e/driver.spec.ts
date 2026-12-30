import { expect, test, type Page } from "@playwright/test";

// The Driver screen against a fake desktop bridge: no Driver, server or Docker needed.
async function open(page: Page, off: boolean, path = "/driver", failing = "", mounts?: unknown[]) {
  await page.addInitScript(({ isOff, failing, mounts }) => {
    const state = { off: isOff, ran: [] as string[] };
    const answers: Record<string, () => unknown> = {
      "driver status": () => ({ phase: "active", off: state.off, modules: ["core", "fs"], running: !state.off, profile: "balanced", core: { running: "native", why: "AV_DRIVER_CORE=auto" },
        settings: { "verify.limit": "session" }, limits: { memory_cache_mb: 256, disk_cache_gb: 20, workers: 8, inflight_mb: 128 } }),
      "driver modules": () => ({ modules: [{ name: "core", title: "Core: lifecycle, configuration, health", required: true, enabled: true },
        { name: "fs", title: "Filesystem: mounts", required: false, enabled: true }] }),
      "driver cache status": () => ({ bytes: 0, mount_indexes: 2 }),
      "fs mounts": () => ({ mounts: mounts ?? [{ id: "m1", path: "C:/mounts/model", mode: "overlay", commit: "abcdef0123456789", open_files: 0 }] }),
      "quiet status": () => ({ mode: "auto", active: false, reasons: [] }),
      "fs diff": () => ({ added: ["notes.txt"], modified: [], removed: [] }),
      "fs restore-point list": () => ({ points: [] }),
    };
    (window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = {
      invoke: async (command: string, args: { argv?: string[] } = {}) => {
        if (command === "driver_state") return String(state.off);
        if (command !== "av_run") return null;
        const line = (args.argv ?? []).join(" ");
        if (line === "driver on") state.off = false;
        if (line === "driver off") state.off = true;
        if (failing && line.startsWith(failing))
          return { code: 1, stdout: JSON.stringify({ ok: false, data: null, error: { code: "validation", message: "broken" } }), stderr: "" };
        const key = Object.keys(answers).find((k) => line.startsWith(k));
        return { code: 0, stdout: JSON.stringify({ ok: true, data: key ? answers[key]() : {}, error: null }), stderr: "" };
      },
    };
    window.localStorage.setItem("av.onboarded", "1");
  }, { isOff: off, failing, mounts });
  await page.goto(path);
}

test("switch off and on again", async ({ page }) => {
  await open(page, true);
  await expect(page.getByText("Off. Uses no memory.")).toBeVisible();
  await expect(page.getByText("Mounted versions")).toHaveCount(0);
  await page.getByRole("switch", { name: "AV Driver" }).click();
  await expect(page.getByText("Mounted versions")).toBeVisible();
});

test("an overlay shows its changes, on a narrow screen too", async ({ page }) => {
  await open(page, false, "/driver?repo=C:/repo&ref=main");
  await page.getByRole("button", { name: "Details of C:/mounts/model" }).click();
  await expect(page.getByRole("button", { name: "Discard 1 changed file" })).toBeVisible();
  await expect(page.getByLabel("Repository folder")).toHaveValue("C:/repo");
  if (process.env.AV_E2E_SHOTS) await page.screenshot({ path: `${process.env.AV_E2E_SHOTS}/driver-wide.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  if (process.env.AV_E2E_SHOTS) await page.screenshot({ path: `${process.env.AV_E2E_SHOTS}/driver-narrow.png`, fullPage: true });
});

test("shows which core runs, and the keyboard alone switches it", async ({ page }) => {
  await open(page, false);
  await expect(page.getByText("Core: native")).toBeVisible();
  await expect(page.getByText("2 saved mount indexes.")).toBeVisible();
  await page.getByRole("switch", { name: "AV Driver" }).focus();
  await page.keyboard.press("Space");
  await page.getByRole("button", { name: "Switch off anyway" }).focus(); // an overlay is mounted: it asks first
  await page.keyboard.press("Enter");
  await expect(page.getByText("Off. Uses no memory.")).toBeVisible();
});

test("says what failed and offers to try again", async ({ page }) => {
  await open(page, false, "/driver", "driver status");
  await expect(page.getByRole("button", { name: /retry|try again/i })).toBeVisible();
});

test("nothing mounted says how to start", async ({ page }) => {
  await open(page, false, "/driver", "", []);
  await expect(page.getByText("Nothing is mounted")).toBeVisible();
});
