// The header must follow the current vault without a page load: after create, clone, switch and branch changes.
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TopBar } from "../TopBar";
import { VaultsPanel } from "@/areas/vault/VaultsPanel";
import { useRepo } from "@/components/useRepo";
import { forgetRepo, rememberRepo } from "@/lib/recent";
import { browser, envelope, registry } from "./helpers";
import { fakeAv } from "./fakeAv";

const bar = <TopBar health={null} loading={false} onRefresh={() => {}} />;
const header = () => within(screen.getByLabelText("Current vault"));
const project = { project_id: "p1", project_name: "vision", commit_count: 1, last_push: null };
const branches = (name: string) => envelope({ branches: [{ name, current: true }] });
const status = envelope({ branch: "main", staged: [], modified: [], deleted: [], removed: [], untracked: [], queued: 0 });

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  browser();
  vi.unstubAllGlobals();
});

describe("current vault in the header", () => {
  it.each([
    ["New vault", "C:/work/fresh", "fresh"],
    ["Get a local copy of vision", "C:/work", "vision"],
  ])("updates at once after %s", async (button, picked, name) => {
    registry({ "GET /api/projects": { projects: [project] } });
    fakeAv({ status, branch: branches("main") }, { "plugin:dialog|open": () => picked });
    render(<>{bar}<VaultsPanel selectedProjectId={null} onOpen={() => {}} /></>);
    expect(header().getByRole("link", { name: "Choose a vault" })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: new RegExp(button) }));
    expect(await header().findByText(name)).toBeInTheDocument();
    expect(await header().findByText("main")).toBeInTheDocument();
  });

  it("follows a switch of folder, a changed branch and a removed folder", async () => {
    let branch = "main";
    fakeAv({ branch: () => branches(branch), switch: () => ((branch = "exp"), envelope({})) });
    function Switcher() {
      const { run } = useRepo("C:/work/two", () => {});
      return <button type="button" onClick={() => run(["switch", "exp"])}>switch</button>;
    }
    rememberRepo("C:/work/one");
    render(<>{bar}<Switcher /></>);
    expect(await header().findByText("one")).toBeInTheDocument();
    rememberRepo("C:/work/two");
    expect(await header().findByText("two")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "switch" }));
    expect(await header().findByText("exp")).toBeInTheDocument();
    forgetRepo("C:/work/two");
    expect(await header().findByRole("link", { name: "Choose a vault" })).toBeInTheDocument();
  });
});
