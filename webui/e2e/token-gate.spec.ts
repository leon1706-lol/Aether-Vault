import { expect, test } from "@playwright/test";

// Browser-level Protected-mode coverage. Runs after dashboard/weight-diff specs against
// the same seeded database — the workflow restarts the server in Protected mode before
// this file executes. Covers the wiring no component test can: #handoff= redemption →
// localStorage persistence → URL stripped → authenticated data renders; and a cleared
// browser showing the manual entry prompt instead of registry data.

const OWNER_TOKEN = "owner-browser-secret";

// Every API response the page produces, echoed into the Playwright log — turns any
// failure into a self-diagnosing one (status codes are what the CORS/#75 bug class hid).
test.beforeEach(async ({ page }, testInfo) => {
  page.on("response", (r) => {
    if (r.url().startsWith(API)) {
      console.log(`[net] ${testInfo.title} :: ${r.status()} ${r.request().method()} ${r.url()}`);
    }
  });
});

const API = process.env.AV_E2E_API ?? "http://localhost:8000";

async function handoffCode(request: import("@playwright/test").APIRequestContext): Promise<string> {
  const res = await request.post(`${API}/api/auth/handoff`, { headers: { Authorization: `Bearer ${OWNER_TOKEN}` } });
  expect(res.ok()).toBeTruthy();
  return (await res.json()).code as string;
}

test("#handoff= code: redeemed, stripped from the URL, session kept in memory, dashboard renders", async ({
  page,
  request,
}) => {
  const code = await handoffCode(request);
  await page.goto(`/#handoff=${code}`);

  // The fragment is removed immediately so it never lingers in history or the address bar.
  await expect(page).toHaveURL((u) => !u.hash.includes("handoff"));

  // The long-lived token is never stored; only a non-secret flag marks that a refresh cookie exists.
  await expect(page.getByText("v2 checkpoint").first()).toBeVisible({ timeout: 15_000 });
  const storage = await page.evaluate(() => JSON.stringify({ ...window.localStorage }));
  expect(storage).not.toContain(OWNER_TOKEN);
  expect(storage).not.toContain(code);
  const cookies = await page.context().cookies();
  const refresh = cookies.find((c) => c.name === "av_handoff");
  expect(refresh?.httpOnly).toBe(true);
  expect(await page.evaluate(() => document.cookie)).not.toContain("av_handoff");
  await expect(page.locator("#nav-dashboard")).toBeVisible();
});

test("second visit stays unlocked through the refresh cookie, with no token in the URL", async ({ page, request }) => {
  await page.goto(`/#handoff=${await handoffCode(request)}`);
  await expect(page.getByText("v2 checkpoint").first()).toBeVisible({ timeout: 15_000 });

  await page.goto("/");
  await expect(page.getByText("v2 checkpoint").first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("This registry is protected")).toHaveCount(0);
});

test("a used code does not unlock a second browser; the old ?av_token= link no longer works", async ({ page, request }) => {
  const code = await handoffCode(request);
  expect((await request.post(`${API}/api/auth/handoff/redeem`, { data: { code } })).ok()).toBeTruthy();
  await page.goto(`/#handoff=${code}`);
  await expect(page.getByText("This registry is protected", { exact: true })).toBeVisible({ timeout: 15_000 });

  await page.goto(`/?av_token=${OWNER_TOKEN}`);
  await expect(page).toHaveURL((u) => !u.search.includes("av_token"));
  await expect(page.getByText("This registry is protected", { exact: true })).toBeVisible({ timeout: 15_000 });
});

test("unknown browser shows the entry prompt instead of registry data", async ({ page }) => {
  await page.goto("/");
  // First fetches fire without a token → 401 → setUnauthorizedHandler shows the prompt.
  // { exact: true }: per-panel error states render the same "This registry is protected"
  // message too, so only an exact match on TokenGate's own shorter title is unambiguous.
  await expect(
    page.getByText("This registry is protected", { exact: true })
  ).toBeVisible({ timeout: 15_000 });

  // Manual path: enter the token → reload → same unlocked state as the handoff flow.
  await page.locator('input[type="password"]').fill(OWNER_TOKEN);
  await page.getByRole("button", { name: "Continue" }).click();

  await expect(page.getByText("v2 checkpoint").first()).toBeVisible({ timeout: 15_000 });
});
