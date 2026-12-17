// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";

import { COMMANDS, buildArgv, findCommand, missingRequired, parseResult, runArgv, searchCommands, type Command } from "../cli";
import { setSessionToken } from "../session";
import { browser, desktop, envelope } from "../../components/__tests__/helpers";

const command: Command = {
  path: ["demo", "run"],
  help: "A demo",
  destructive: false,
  bridge: true,
  section: "Work",
  params: [
    { name: "force", kind: "option", type: "flag", flag: "--force", required: false, multiple: false },
    { name: "tag", kind: "option", type: "text", flag: "--tag", required: false, multiple: true },
    { name: "files", kind: "argument", type: "text", required: true, multiple: true },
  ],
};

beforeEach(() => {
  browser();
  setSessionToken(null);
});

describe("argument lists", () => {
  it("puts flags, options and arguments in order and guards dashes", () => {
    expect(buildArgv(command, { force: true, tag: "a\n b \n", files: "x.bin" })).toEqual(
      ["demo", "run", "--force", "--tag=a", "--tag=b", "x.bin"]
    );
    expect(buildArgv(command, { force: false, files: "-x" })).toEqual(["demo", "run", "--", "-x"]);
    expect(missingRequired(command, { files: "  " })).toEqual(["files"]);
    expect(missingRequired(command, { files: "a" })).toEqual([]);
  });

  it("finds commands by name and help, never the owner's", () => {
    expect(findCommand("commit")?.section).toBe("Work");
    expect(COMMANDS.some((c) => c.path[0] === "owner")).toBe(false);
    expect(searchCommands("trash empty")[0].path).toEqual(["trash", "empty"]);
    expect(searchCommands("", [command])).toHaveLength(1);
    expect(searchCommands("status")[0].path).toEqual(["status"]);
    expect(searchCommands("Commit")[0].path).toEqual(["commit"]);
    expect(searchCommands("run l")[0].path).toEqual(["run", "list"]);
  });
});

describe("results", () => {
  it("reads envelopes, plain output and failures", () => {
    expect(parseResult(envelope([1]))).toMatchObject({ ok: true, data: [1], error: null });
    expect(parseResult(envelope(null, false, { code: "validation", message: "no" })).error).toBe("validation: no");
    expect(parseResult({ code: 0, stdout: `warning\n${JSON.stringify({ ok: true, data: 2 })}` }).data).toBe(2);
    expect(parseResult({ code: 0, stdout: "plain" })).toMatchObject({ ok: true, data: "plain" });
    expect(parseResult({ code: 2, stdout: "", stderr: "usage" }).error).toBe("usage");
    expect(parseResult({ code: 2, stdout: "out" }).error).toBe("out");
    expect(parseResult({ code: 2 }).error).toBe("the command failed");
    expect(parseResult({ cancelled: true }).cancelled).toBe(true);
    expect(parseResult({ error: "av_not_found" }).missing).toBe(true);
    expect(parseResult({ error: "boom" }).error).toBe("boom");
  });

  it("passes the session to av and reports a missing shell", async () => {
    const calls = desktop({ av_run: envelope("ok") });
    await runArgv(["status"], "repo");
    expect(calls).toHaveBeenLastCalledWith("av_run", { argv: ["status"], cwd: "repo", env: {} });
    setSessionToken("t");
    await runArgv(["status"], "repo", { AV_ALERT_URL: "u" });
    expect(calls.mock.calls.at(-1)![1]).toMatchObject({ env: { AV_ACCESS_TOKEN: "t", AV_ALERT_URL: "u" } });
    browser();
    expect((await runArgv(["status"], "")).error).toContain("desktop app");
    desktop({ av_run: () => Promise.reject("refused") });
    expect((await runArgv(["status"], "")).error).toBe("refused");
  });
});
