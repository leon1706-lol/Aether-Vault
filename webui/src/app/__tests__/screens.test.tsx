import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AccountPage, { PlanSection } from "@/areas/accounts/AccountScreen";
import AdminPage from "@/areas/accounts/AdminScreen";
import CommandsPage from "../commands/page";
import ConnectPage from "@/areas/accounts/ConnectScreen";
import DevicePage from "@/areas/accounts/DeviceScreen";
import { setSessionToken } from "@/lib/session";
import { browser, desktop, envelope, registry } from "../../components/__tests__/helpers";

const nav = vi.hoisted(() => ({ params: {} as Record<string, string>, push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => ({ get: (k: string) => nav.params[k] ?? null }),
  useRouter: () => ({ push: nav.push }),
}));

beforeEach(() => {
  window.localStorage.clear();
  setSessionToken(null);
  nav.params = {};
  nav.push.mockReset();
  browser();
});
afterEach(() => vi.unstubAllGlobals());

const click = (name: string | RegExp) => userEvent.click(screen.getByRole("button", { name }));
const type = (label: string | RegExp, text: string) => userEvent.type(screen.getByLabelText(label), text);

describe("commands screen", () => {
  it("belongs to the desktop app", () => {
    render(<CommandsPage />);
    expect(screen.getByText("The command screen is part of the desktop app")).toBeInTheDocument();
  });

  it("picks a repository, an area and a command", async () => {
    const calls = desktop({ av_run: envelope([{ id: "r1" }]), "plugin:dialog|open": "C:/picked" });
    render(<CommandsPage />);
    await click("Browse…");
    expect(window.localStorage.getItem("av.repo")).toBe("C:/picked");
    await click("Status");
    await userEvent.click(screen.getByRole("tab", { name: "Runs" }));
    await userEvent.click(screen.getAllByRole("button", { name: "run list" })[0]);
    expect(await screen.findByText("r1")).toBeInTheDocument();
    await click("run start");
    expect(screen.getByRole("form", { name: "run start" })).toBeInTheDocument();
    await type("Search commands", "trash empty");
    await click("trash empty");
    expect(screen.getByRole("form", { name: "trash empty" })).toBeInTheDocument();
    expect(calls).toHaveBeenCalledWith("av_run", { argv: ["run", "list"], cwd: "C:/picked", env: {} });
  });

  it("opens the command or area named in the address", () => {
    desktop({ "plugin:dialog|open": null });
    nav.params = { cmd: "policy set" };
    const { unmount } = render(<CommandsPage />);
    expect(screen.getByRole("form", { name: "policy set" })).toBeInTheDocument();
    unmount();
    nav.params = { group: "Research" };
    render(<CommandsPage />);
    expect(screen.getByRole("tab", { name: "Research" })).toHaveAttribute("aria-selected", "true");
  });

  it("keeps the folder when the dialog is closed", async () => {
    window.localStorage.setItem("av.repo", "C:/kept");
    desktop({ "plugin:dialog|open": null });
    render(<CommandsPage />);
    await click("Browse…");
    expect(screen.getByLabelText("Repository folder")).toHaveValue("C:/kept");
    await type("Repository folder", "2");
    expect(window.localStorage.getItem("av.repo")).toBe("C:/kept2");
  });
});

describe("device confirmation", () => {
  it("asks to sign in first, then approves the code", async () => {
    nav.params = { user_code: "ABCD-EFGH" };
    const fetchMock = registry({
      "POST /api/account/login": { access_token: "a", expires_in: 900 },
      "POST /api/account/device/approve": { status: "approved" },
    });
    render(<DevicePage />);
    await type("Email or username", "ann");
    await type("Password", "secret");
    await click("Sign in");
    await click("Approve");
    expect(await screen.findByRole("status")).toHaveTextContent("Approved");
    const body = JSON.parse(String(fetchMock.mock.calls.at(-1)![1]!.body));
    expect(body).toEqual({ user_code: "ABCD-EFGH" });
    await type("Code", "x");
  });

  it("goes straight to the code when already signed in, and asks for the two-step code", async () => {
    window.localStorage.setItem("av.session", "1");
    registry({ "POST /api/account/refresh": { access_token: "a", expires_in: 900 } });
    render(<DevicePage />);
    expect(await screen.findByLabelText("Code")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
  });

  it("shows why the sign-in failed", async () => {
    let step = 0;
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ detail: { error: step++ ? "invalid_credentials" : "totp_required" } }), { status: 401 })));
    render(<DevicePage />);
    await type("Email or username", "ann");
    await type("Password", "secret");
    await click("Sign in");
    await type("Two-step code", "000000");
    await click("Sign in");
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid credentials");
  });
});

describe("first start", () => {
  it("offers Private only on the desktop", () => {
    render(<ConnectPage />);
    expect(screen.queryByRole("tab", { name: "Private" })).toBeNull();
  });

  it("creates a private account, sets a PIN and marks the start as done", async () => {
    const calls = desktop({ account_add: null, account_set_pin: null });
    render(<ConnectPage />);
    await userEvent.click(screen.getByRole("tab", { name: "Private" }));
    await type("Name on this computer", "me");
    await click("Continue");
    await userEvent.type(screen.getByLabelText("PIN", { selector: "input" }), "1234");
    await userEvent.click(screen.getByRole("checkbox"));
    await click("Set PIN");
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/"));
    expect(calls).toHaveBeenCalledWith("account_set_pin", { name: "me", pin: "1234", stay: false });
    expect(window.localStorage.getItem("av.onboarded")).toBe("1");
  });

  it("joins a Cooperation, and the PIN can be skipped", async () => {
    desktop({ account_add: null });
    const fetchMock = registry({
      "GET /api/health": {},
      "POST /api/account/signup": { status: "created" },
      "POST /api/account/login": { access_token: "a", refresh_token: "r", expires_in: 900 },
    });
    render(<ConnectPage />);
    await userEvent.click(screen.getByRole("tab", { name: "Join a Cooperation" }));
    await type("Invite code", "code");
    await type("Username", "bob");
    await type(/^Password/, "long password");
    await click("Join");
    await click("Skip");
    expect(nav.push).toHaveBeenCalledWith("/");
    expect(fetchMock.mock.calls.map((c) => String(c[0]).split("/api/")[1])).toEqual(["health", "account/signup", "account/login"]);
  });

  it("signs in to a server and names the account", async () => {
    desktop({ account_add: null });
    registry({ "GET /api/health": {}, "POST /api/account/login": { access_token: "a", expires_in: 900 } });
    render(<ConnectPage />);
    await userEvent.click(screen.getByRole("tab", { name: "Sign in" }));
    await click("Use this server");
    expect(await screen.findByRole("status")).toHaveTextContent("Using");
    await type("Name on this computer", "w");
    await type("Email or username", "ann");
    await type("Password", "secret");
    await click("Sign in");
    expect(await screen.findByText("PIN for w")).toBeInTheDocument();
  });

  it("goes straight on after a browser sign-in and tests the connection", async () => {
    registry({ "GET /api/health": {}, "POST /api/account/login": { access_token: "a", expires_in: 900 } });
    render(<ConnectPage />);
    await click("Test connection");
    expect(await screen.findByRole("status")).toHaveTextContent("answered");
    await userEvent.click(screen.getByRole("tab", { name: "Sign in" }));
    await type("Email or username", "ann");
    await type("Password", "secret");
    await click("Sign in");
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/"));
  });
});

const me = {
  id: "u1", email: "ann@x.org", username: null, email_verified: true, two_step: false, platform_role: "admin",
  workspace: "w1", workspaces: [{ id: "w1", name: "One", plan: "team" }, { id: "w2", name: "Two", plan: null }],
};

const accountRoutes = {
  "GET /api/account/me": me,
  "GET /api/billing/status": { mode: "sandbox", plan: null, access: "active", users: 1, stored_bytes: 5e9,
    storage_limit_bytes: null, subscription: null },
  "GET /api/account/trial": { used: false, days_left: null, ends_at: null },
  "GET /api/account/sessions": [{ id: "s1", device: "app", ip: "1.2.3.4", last_used: "2026-12-01T00:00:00", current: true },
    { id: "s2", device: "", ip: null, last_used: "2026-12-01T00:00:00", current: false }],
  "GET /api/account/options": { oauth: ["github"] },
  "GET /api/tokens": { tokens: [{ id: "t1", name: "ci", prefix: "abc", expires_at: null, revoked_at: null },
    { id: "t2", name: "old", prefix: "def", expires_at: "2027-01-01", revoked_at: "2026-01-01" }] },
  "GET /api/licenses": [],
  "GET /api/support/tickets": [{ id: "k1", subject: "Help", status: "answered" }],
  "GET /api/support/tickets/k1": { subject: "Help", messages: [{ from_staff: true, body: "Hi" }, { body: "Me" }] },
};

const posts = Object.fromEntries(
  ["account/trial", "account/logout", "account/workspaces/switch", "licenses/redeem", "support/tickets",
    "support/tickets/k1/reply", "support/tickets/k1/close", "support/grant", "tokens/t1/revoke"].map((p) => [`POST /api/${p}`, {}]));

describe("account page", () => {
  it("asks to sign in when nobody is", async () => {
    nav.params = { checkout: "cancelled" };
    registry({ "GET /api/account/me": [401, { detail: { error: "sign_in_required" } }] });
    render(<AccountPage />);
    expect(await screen.findByText("sign in required")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("nothing changed");
    expect(screen.getByRole("link", { name: "Join the waitlist" })).toBeInTheDocument();
  });

  it("shows everything about the account and acts on it", async () => {
    nav.params = { checkout: "done", ticket: "k1" };
    const fetchMock = registry({
      ...accountRoutes, ...posts,
      "DELETE /api/account/sessions/s2": {}, "DELETE /api/support/grant": {},
      "POST /api/tokens": { token: "av_new" },
    });
    vi.stubGlobal("location", { assign: vi.fn(), href: "http://localhost/account" });
    desktop({ service_status: {}, backend_autostart: false, account_list: [] });
    render(<AccountPage />);
    expect(await screen.findByText("ann@x.org")).toBeInTheDocument();
    await screen.findByText("Support:");
    await click("Start the 14-day Team trial");
    await click("Switch to Two");
    await click("End");
    await click("Revoke");
    await type("New token name", "new");
    await click("Create token");
    expect(await screen.findByText(/av_new/)).toBeInTheDocument();
    await type("License key", "AVLIC1.x");
    await click("Redeem");
    await type("Reply", "thanks");
    await click("Send reply");
    await click("Close ticket");
    await click(/Help · answered/);
    await type("Subject", "s");
    await type("What happened", "b");
    await click("Send");
    await click("24 h");
    await click("End access");
    await click("Sign out");
    await waitFor(() => expect(window.location.assign).toHaveBeenCalledWith("/account"));
    const sent = fetchMock.mock.calls.filter((c) => c[1]?.method !== "GET").map((c) => `${c[1]!.method} ${new URL(String(c[0])).pathname}`);
    for (const expected of ["POST /api/account/trial", "DELETE /api/account/sessions/s2", "POST /api/tokens/t1/revoke",
      "POST /api/licenses/redeem", "POST /api/support/tickets/k1/reply", "POST /api/support/grant", "DELETE /api/support/grant"]) {
      expect(sent).toContain(expected);
    }
  });

  it("shows why a part is not available", async () => {
    registry({ "GET /api/account/me": { ...me, platform_role: null, workspaces: [me.workspaces[0]], workspace: "gone" },
      "GET /api/account/options": { oauth: [] } });
    render(<AccountPage />);
    expect(await screen.findByText("gone")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText("not found").length).toBeGreaterThan(2));
  });
});

describe("plan and billing", () => {
  const status = (subscription: unknown, extra = {}) => ({ mode: "sandbox", plan: "team", access: "active", users: 2,
    stored_bytes: 1, storage_limit_bytes: 2e9, subscription, ...extra });

  it("starts a checkout for a private buyer and for a company", async () => {
    const fetchMock = registry({
      "GET /api/billing/status": status(null), "GET /api/account/trial": { used: true, days_left: 3, ends_at: "2026-12-20T00" },
      "POST /api/billing/checkout": { url: "https://pay.example/1" },
    });
    const go = vi.fn();
    render(<PlanSection go={go} />);
    expect(await screen.findByText(/3 days left/)).toBeInTheDocument();
    await type("Users", "3");
    await userEvent.click(screen.getByRole("checkbox"));
    await click("Continue to payment");
    await waitFor(() => expect(go).toHaveBeenCalledWith("https://pay.example/1"));
    await userEvent.selectOptions(screen.getByLabelText("Are you buying for a company?"), "company");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Plan" }), "enterprise");
    await userEvent.clear(screen.getByLabelText("Users"));
    await type("Company name", "Acme");
    await userEvent.clear(screen.getByLabelText("Country (two letters)"));
    await type("Country (two letters)", "at");
    await click("Continue to payment");
    await waitFor(() => expect(go).toHaveBeenCalledTimes(2));
    const bodies = fetchMock.mock.calls.filter((c) => c[1]?.method === "POST").map((c) => JSON.parse(String(c[1]!.body)));
    expect(bodies[0]).toEqual({ plan: "team", buyer: "private", country: "DE", users: 3, withdrawal_consent: true });
    expect(bodies[1]).toEqual({ plan: "enterprise", buyer: "company", country: "AT", company: { name: "Acme" } });
  });

  it("manages a running subscription", async () => {
    const fetchMock = registry({
      "GET /api/billing/status": status({ plan: "team", status: "active", users: 2, monthly_cents: 3000, currency: "eur",
        period_end: "2027-01-01T00:00:00", ends_at: null }),
      "GET /api/account/trial": { used: true, days_left: 0, ends_at: null },
      "POST /api/billing/users": {}, "POST /api/billing/cancel": {}, "POST /api/billing/storage-limit": {},
      "POST /api/billing/portal": { url: "https://portal.example" },
    });
    const go = vi.fn();
    render(<PlanSection go={go} />);
    expect(await screen.findByText("€30.00 plus VAT")).toBeInTheDocument();
    await type("Users", "4");
    await click("Change users");
    await click("Payment details and invoices");
    await click("Cancel subscription");
    await click("Save storage limit");
    await type(/Most to pay/, "500");
    await click("Save storage limit");
    await waitFor(() => expect(go).toHaveBeenCalledWith("https://portal.example"));
    const bodies = fetchMock.mock.calls.filter((c) => c[1]?.method === "POST").map((c) => String(c[1]!.body));
    expect(bodies).toEqual(expect.arrayContaining(['{"users":4}', '{"cap_cents":null}', '{"cap_cents":500}']));
  });

  it("says when nothing is sold", async () => {
    registry({ "GET /api/billing/status": status(null, { mode: "off" }), "GET /api/account/trial": { used: false } });
    render(<PlanSection go={vi.fn()} />);
    expect(await screen.findByText("This server does not sell anything.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Join the waitlist" })).toHaveAttribute("href",
      expect.stringMatching(/discussions\/categories\/waitlist$/));
  });

  it("goes to the payment page through the window from the page itself", async () => {
    registry({ ...accountRoutes, "POST /api/billing/checkout": { url: "https://pay.example/2" } });
    const assign = vi.fn();
    vi.stubGlobal("location", { assign, href: "http://localhost/account" });
    render(<AccountPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Continue to payment" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://pay.example/2"));
  });
});

const price = { base: 1, per_user: 0, included_users: 1, max_users: 1, storage_gb: 1, storage_per_user_gb: 0 };
const adminRoutes = {
  "GET /api/account/me": { platform_role: "admin" },
  "GET /api/platform/health": { accounts: 2 },
  "GET /api/platform/revenue": { subscriptions: 1, past_due: 0, monthly_cents: { eur: 1500 }, by_plan: { team: 1 } },
  "GET /api/platform/accounts": { total: 1, accounts: [{ id: "c1", email: "c@x.org", suspended: false }] },
  "GET /api/platform/accounts/c1": { id: "c1", suspended: false },
  "GET /api/platform/workspaces": [{ id: "w1" }],
  "GET /api/platform/workspaces/w1/content": { commits: [] },
  "GET /api/platform/prices": { currency: "eur", plans: { pro: price }, discounts: {}, not_accepted: [] },
  "GET /api/platform/trials": [{ id: "tr1", workspace: "w1" }],
  "GET /api/platform/licenses": [],
  "GET /api/platform/discounts": [{ id: "d1", program: "startup" }],
  "GET /api/platform/tickets": [{ id: "k1", subject: "Help", status: "open", due_at: null }],
  "GET /api/platform/tickets/k1": { subject: "Help" },
  "GET /api/platform/staff": [],
  "GET /api/platform/audit": [],
  "GET /api/driver/profiles": [{ name: "train", project_id: "p1" }],
  "GET /api/driver/mounts": [],
};
const adminChanges = [
  "POST /api/platform/accounts/c1/suspend", "DELETE /api/platform/accounts/c1", "PUT /api/platform/workspaces/w1/plan",
  "POST /api/platform/prices/preview", "POST /api/platform/prices", "POST /api/platform/prices/undo",
  "POST /api/platform/trials/tr1/reset", "DELETE /api/platform/discounts/d1", "POST /api/platform/discounts",
  "POST /api/platform/tickets/k1/reply", "POST /api/platform/staff", "POST /api/platform/staff/revoke",
];

describe("admin dashboard", () => {
  it("is closed without a platform role", async () => {
    registry({ "GET /api/account/me": { platform_role: null } });
    render(<AdminPage />);
    expect(await screen.findByText("This account has no admin or developer role.")).toBeInTheDocument();
  });

  it("says why it could not check", async () => {
    registry({ "GET /api/account/me": [401, { detail: { error: "sign_in_required" } }] });
    render(<AdminPage />);
    expect(await screen.findByText("sign in required")).toBeInTheDocument();
  });

  it("reads and changes everything through the platform routes", async () => {
    const fetchMock = registry({ ...adminRoutes, ...Object.fromEntries(adminChanges.map((c) => [c, { ok: 1 }])) });
    const confirm = vi.fn().mockReturnValue(false);
    vi.stubGlobal("confirm", confirm);
    render(<AdminPage />);
    const tab = async (name: string) => userEvent.click(await screen.findByRole("tab", { name }));
    const press = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
    expect(await screen.findByText("€15.00")).toBeInTheDocument();

    await tab("Customers");
    await type("Search customers", "c@");
    await press("Search");
    await press("c@x.org");
    await press("Suspend");
    await press("Delete account");
    expect(fetchMock.mock.calls.some((c) => c[1]?.method === "DELETE")).toBe(false);
    confirm.mockReturnValue(true);
    await press("Delete account");

    await tab("Workspaces");
    await type("Workspace id", "w1");
    await press("Grant plan");
    await press(/View content/);
    expect(await screen.findByText("commits")).toBeInTheDocument();
    for (const label of ["Plan", "Days", "Users"]) await userEvent.type(screen.getByLabelText(label, { selector: "input" }), "1");

    await tab("Prices");
    await type("New value (euros for money, as on the command line)", "5");
    await press("Preview");
    await press("Apply");
    await press("Undo last change");
    await type("Or adjust by (+10% or -2)", "+10%");
    await press("Preview");
    for (const label of ["Field", "Plan, discount:NAME or service:NAME"]) await type(label, "x");

    await tab("Trials and licenses");
    await press("Reset w1");

    await tab("Discounts");
    await press("Remove startup");
    await type("Workspace id", "w1");
    await type("Program", "x");
    await press("Approve discount");

    await tab("Tickets");
    await press(/Help · open/);
    await type("Answer", "done");
    await press("Send answer");

    await tab("Staff");
    await type("Email", "d@x.org");
    await userEvent.selectOptions(screen.getByLabelText("Role"), "admin");
    await press("Give role");
    await press("Take role away");

    await tab("Audit");
    await tab("Driver");
    expect(await screen.findByText("train")).toBeInTheDocument();
    await waitFor(() => {
      const sent = fetchMock.mock.calls.filter((c) => c[1]?.method !== "GET")
        .map((c) => `${c[1]!.method} ${new URL(String(c[0])).pathname}`);
      for (const change of adminChanges) expect(sent).toContain(change);
    });
  });

  it("shows an empty ticket list and a refusal", async () => {
    registry({ "GET /api/account/me": { platform_role: "developer" }, "GET /api/platform/tickets": [] });
    render(<AdminPage />);
    expect((await screen.findAllByRole("alert")).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole("tab", { name: "Tickets" }));
    expect(await screen.findByText("No tickets.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Overview" }));
  });
});
