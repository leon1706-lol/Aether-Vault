import { expect, test, type Page } from "@playwright/test";

// The Plugin Store against a fake desktop bridge: no store, server or Docker needed.
type State = "filled" | "empty" | "failing";

async function open(page: Page, state: State) {
  await page.addInitScript((state) => {
    const rows = state === "empty" ? [] : [
      { id: "git", name: "git", title: "Git", label: "admin", kind: "source", description: "Git repositories with their history.",
        publisher: "Aether-Vault", included: true, state: "included", version: "1.16.0", tested_with: ["real"] },
      { id: "csv-registry", name: "CSV registry", label: "public", kind: "source", description: "Reads a list of files.",
        publisher: "Someone", state: "", version: "1.0.0" },
    ];
    (window as unknown as { __TAURI_INTERNALS__: unknown }).__TAURI_INTERNALS__ = {
      invoke: async (command: string, args: { argv?: string[] } = {}) => {
        if (command !== "av_run") return null;
        const line = (args.argv ?? []).join(" ");
        if (state === "failing")
          return { code: 1, stdout: JSON.stringify({ ok: false, data: null, error: { code: "validation", message: "broken store" } }), stderr: "" };
        const data = line.startsWith("plugin search") ? { plugins: rows, note: "" }
          : line.startsWith("plugin info")
            ? { entry: { ...rows[1], license: "MIT", versions: [{ version: "1.0.0", permissions: { network: ["example.org"] } }] } }
            : {};
        return { code: 0, stdout: JSON.stringify({ ok: true, data, error: null }), stderr: "" };
      },
    };
    window.localStorage.setItem("av.onboarded", "1");
  }, state);
  await page.goto("/plugins");
}

const shot = async (page: Page, name: string) => {
  if (process.env.AV_E2E_SHOTS) await page.screenshot({ path: `${process.env.AV_E2E_SHOTS}/${name}.png`, fullPage: true });
};

test("the keyboard opens a plugin and installs it after a question, on a narrow screen too", async ({ page }) => {
  await open(page, "filled");
  await page.getByTestId("row-csv-registry").focus();
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: "Install", exact: true }).click();
  await expect(page.getByText("This plugin is written by Someone, not by Aether-Vault.")).toBeVisible();
  await shot(page, "plugins-wide");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await shot(page, "plugins-narrow");
  await page.getByRole("button", { name: "Install it" }).press("Enter");
  await expect(page.getByText("Installed.")).toBeVisible();
});

test("says so when there is nothing, or nothing can be read", async ({ page }) => {
  await open(page, "empty");
  await expect(page.getByText("No plugin matches")).toBeVisible();
  await open(page, "failing");
  await expect(page.getByText(/broken store/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
});
