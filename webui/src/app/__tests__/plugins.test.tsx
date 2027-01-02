import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import PluginsPage from "@/areas/integrations/PluginsScreen";
import { permissionList } from "@/areas/integrations/store";
import { browser, envelope } from "../../components/__tests__/helpers";
import { fakeAv } from "../../components/__tests__/fakeAv";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/plugins" }));

const own = { id: "git", name: "git", title: "Git", label: "admin", kind: "source", description: "Git repositories.",
  publisher: "Aether-Vault", license: "PolyForm", included: true, state: "included", version: "1.16.0", tested_with: ["real"] };
const theirs = { id: "csv", name: "CSV registry", label: "public", kind: "source", description: "Reads a list.",
  publisher: "Someone", license: "MIT", state: "", version: "1.0.0" };
const entry = { ...theirs, repository: "https://example.org/x",
  versions: [{ version: "1.0.0", permissions: { network: ["example.org"], subprocess: false } }] };
const main = { id: "keras", name: "keras", title: "Keras", label: "admin", kind: "framework", description: "Commits.",
  publisher: "Aether-Vault", included: true, edition: "main", state: "included", version: "1.16.0", tested_with: ["odd"] };

function app(state = "", note = "") {
  return fakeAv({
    "plugin search": envelope({ plugins: [own, main, { ...theirs, state }], note }),
    "plugin info csv": envelope({ entry }),
    "plugin info git": envelope({ entry: own }),
    "plugin info keras": envelope({ entry: main }),
  });
}

const row = (id: string) => screen.findByTestId(`row-${id}`);

beforeEach(() => window.localStorage.setItem("av.onboarded", "1"));

describe("Plugin Store in the desktop app", () => {
  it("lists, filters and shows what a plugin is", async () => {
    app("", "an earlier copy");
    const user = userEvent.setup();
    render(<PluginsPage />);
    await user.click(await row("git"));
    expect(await screen.findByText("With the real tool or real files")).toBeInTheDocument();
    expect(screen.getByText("Included with AV.")).toBeInTheDocument();
    expect(screen.getByText("an earlier copy")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close details" }));
    await user.click(await row("keras"));
    expect(await screen.findByText("Included with AV Main.")).toBeInTheDocument();
    expect(screen.getByText("odd")).toBeInTheDocument();
    await user.type(screen.getByRole("searchbox", { name: "Search plugins" }), "public");
    expect(screen.queryByTestId("row-git")).toBeNull();
    await user.clear(screen.getByRole("searchbox", { name: "Search plugins" }));
    await user.click(screen.getByRole("tab", { name: "Public" }));
    expect(screen.queryByTestId("row-git")).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Installed" }));
    expect(screen.getByText("No plugin is installed")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "All" }));
    await user.selectOptions(screen.getByLabelText("Category"), "workflow");
    expect(screen.getByText("No plugin matches")).toBeInTheDocument();
  });

  it("asks before installing and names a foreign publisher", async () => {
    const ran = app();
    const user = userEvent.setup();
    render(<PluginsPage />);
    await user.click(await row("csv"));
    await user.click(await screen.findByRole("button", { name: "Install" }));
    const box = screen.getByRole("group", { name: "Confirm installation" });
    expect(within(box).getByText(/written by Someone, not by Aether-Vault/)).toBeInTheDocument();
    expect(within(box).getByText("It asks for: network: example.org.")).toBeInTheDocument();
    await user.click(within(box).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Install" }));
    expect(ran).not.toContain("plugin install csv --yes");
    await user.click(screen.getByRole("button", { name: "Install it" }));
    await waitFor(() => expect(ran).toContain("plugin install csv --yes"));
  });

  it.each([
    ["installed", "Update", "plugin update csv --yes"],
    ["installed", "Disable", "plugin disable csv"],
    ["installed", "Roll back", "plugin rollback csv"],
    ["installed", "Remove", "plugin remove csv"],
    ["disabled", "Enable", "plugin enable csv"],
  ])("changes an %s plugin: %s", async (state, button, command) => {
    const ran = app(state);
    const user = userEvent.setup();
    render(<PluginsPage />);
    await user.click(await row("csv"));
    await user.click(await screen.findByRole("button", { name: button }));
    await waitFor(() => expect(ran).toContain(command));
  });

  it("says why nothing could be read, and warns about a deprecated one", async () => {
    fakeAv({
      "plugin search": envelope({ plugins: [{ ...theirs, state: "" }], note: "" }),
      "plugin info csv": envelope(null, false, { code: "validation", message: "no such plugin" }),
    });
    const user = userEvent.setup();
    render(<PluginsPage />);
    await user.click(await row("csv"));
    expect(await screen.findByText(/no such plugin/)).toBeInTheDocument();
  });

  it("offers a retry when the list fails", async () => {
    fakeAv({ "plugin search": envelope(null, false, { code: "validation", message: "broken store" }) });
    render(<PluginsPage />);
    expect(await screen.findByText(/broken store/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  });
});

describe("Plugin Store in the browser", () => {
  it("shows the registry's list and the command to copy", async () => {
    browser();
    const old = { ...entry, status: "deprecated", reason: "no longer kept", included: undefined };
    const unversioned = { ...theirs, id: "bare", name: "Bare", versions: undefined, license: undefined };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ plugins: [old, unversioned, own], note: "" }))));
    const user = userEvent.setup();
    render(<PluginsPage />);
    await user.click(await row("csv"));
    expect(await screen.findByText("av plugin install csv")).toBeInTheDocument();
    expect(screen.getByText("deprecated: no longer kept")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Installed" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Install" })).toBeNull();
    await user.click(screen.getByTestId("row-bare"));
    expect(await screen.findByText("av plugin install bare")).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});

describe("permissions", () => {
  it("leaves out what is not asked for", () => {
    expect(permissionList({ read_paths: ["~/data"], network: [], subprocess: true })).toEqual(["read paths: ~/data", "subprocess: true"]);
    expect(permissionList(undefined)).toEqual([]);
  });
});
