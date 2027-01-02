import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Panels } from "@/areas/system/driver/Panels";
import { desktop, envelope } from "../../components/__tests__/helpers";

const answers: Record<string, unknown> = {};
let ran: string[] = [];

beforeEach(() => {
  ran = [];
  Object.assign(answers, {
    "driver agent list": { agents: [{ name: "trainer", expired: false }, { name: "old", expired: true }] },
    "driver access list": { rules: [{ agent: "trainer", mount: "train", allow: true, mode: null },
      { agent: "trainer", mount: "eval", allow: false, mode: "overlay" }] },
    "driver agent create": { token: "secret-token" },
    "driver model list": { sessions: [{ name: "llm", pid: 7 }] },
    "driver peer list": { peers: [{ name: "laptop", address: null, revoked: false }, { name: "gone", address: "10.0.0.2:1", revoked: true }],
      shares: { p1: "/repo" }, paused: true },
    "driver fabric status": { joined: true, name: "desk", role: "owner", copies: 2, paused: true,
      members: [{ name: "desk", address: "a:1", state: "ok" }, { name: "node", address: "b:1", state: "ok" }] },
    "driver repair status": { on: true, last_pass: 1_800_000_000,
      report: { checked: 5, repaired: [], lost: [{ object: "a".repeat(64), repository: "/repo" }] } },
    "driver job seal": { commit: "abcdef0123456789", files: 3 },
    "driver job verify": { job: "j1" },
    "driver job release": { job: "j1" },
  });
  desktop({
    av_run: (args: Record<string, unknown>) => {
      const line = (args.argv as string[]).join(" ");
      ran.push(line);
      const key = Object.keys(answers).find((k) => line.startsWith(k));
      return envelope(key ? answers[key] : {});
    },
  });
  render(<Panels />);
});
afterEach(() => vi.restoreAllMocks());

const click = async (name: string | RegExp) => userEvent.click(await screen.findByRole("button", { name }));
const type = async (label: string, text: string) => userEvent.type(screen.getByLabelText(label), text);
const ranLine = (line: string) => waitFor(() => expect(ran).toContain(line));

describe("the panels", () => {
  it("start nothing until asked", () => {
    expect(ran).toEqual([]);
  });

  it("manage agents and rules", async () => {
    await click("Show agents and rules");
    expect(await screen.findByText("allow trainer on train (every mode)")).toBeTruthy();
    expect(screen.getByText("deny trainer on eval (overlay)")).toBeTruthy();
    await click("Revoke trainer");
    await ranLine("driver agent revoke trainer");
    await type("New agent name", "bot");
    await click("Create agent");
    expect(await screen.findByText("Token for bot, shown only now: secret-token")).toBeTruthy();
    await type("Agent", "bot");
    await type("Mount name, label or path", "train");
    await userEvent.selectOptions(screen.getByLabelText("Up to"), "commit");
    await click("Allow");
    await ranLine("driver access allow --mount=train --mode=commit bot");
    await click("Deny");
    await ranLine("driver access deny --mount=train --mode=commit bot");
  });

  it("switch and free models", async () => {
    await click("Show loaded models");
    await type("Version to switch to", "v2");
    await click("Switch llm");
    await ranLine("driver model switch --ref=v2 llm");
    await click("Free llm");
    await ranLine("driver model release llm");
    answers["driver model list"] = { sessions: [] };
    await click("Show loaded models");
    expect(await screen.findByText("No program has a model open.")).toBeTruthy();
  });

  it("manage paired computers and the group", async () => {
    await click("Show paired computers");
    await click("Revoke laptop");
    await ranLine("driver peer revoke laptop");
    await click("Stop sharing /repo");
    await ranLine("driver peer unshare p1");
    await type("Folder to share with paired computers", "/other");
    await click("Share");
    await ranLine("driver peer share /other");
    await click("Show the group");
    await click("Remove node");
    await ranLine("driver fabric revoke node");
    expect(screen.queryByRole("button", { name: "Remove desk" })).toBeNull();
    await click("Leave the group");
    await ranLine("driver fabric leave");
    answers["driver fabric status"] = { joined: false };
    await click("Show the group");
    expect(await screen.findByText("This computer is in no group.")).toBeTruthy();
  });

  it("show what self-repair found", async () => {
    await click("Show results");
    expect(await screen.findByText(/5 checked, 0 repaired, 1 lost/)).toBeTruthy();
    expect(screen.getByText("aaaaaaaaaaaa in /repo")).toBeTruthy();
    await click("Check now");
    await ranLine("driver repair run");
    await click("Turn self-repair off");
    await ranLine("driver repair off");
    answers["driver repair status"] = { on: false, last_pass: null, report: null };
    await click("Show results");
    expect(await screen.findByText(/Off\. No pass yet\./)).toBeTruthy();
    await click("Turn self-repair on");
    await ranLine("driver repair on");
  });

  it("seal, check and release a job", async () => {
    await type("Repository of the job", "/r");
    await type("Job file", "/job.json");
    await click("Seal");
    expect(await screen.findByText("Sealed abcdef012345: 3 files.")).toBeTruthy();
    await ranLine("driver job seal --repo=/r --ref=main --out=/job.json");
    await click("Check the job file");
    expect(await screen.findByText("Job j1 is in order.")).toBeTruthy();
    await click("Release");
    expect(await screen.findByText("Released job j1.")).toBeTruthy();
  });
});
