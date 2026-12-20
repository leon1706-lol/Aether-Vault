import { expect, test } from "@playwright/test";

// The desktop Repository screen against a fake `av` bridge (no registry, no Docker): the whole local workflow.
test("init, add, commit with a metric, branch, compare, restore, add a remote, push, verify", async ({ page }) => {
  await page.addInitScript(() => {
    const ran: string[] = [];
    let initialized = false;
    let staged: string[] = [];
    let commits: object[] = [];
    let branches = [{ name: "main", current: true }];
    let remotes: object[] = [];
    const envelope = (data: unknown, code = 0, error: unknown = null) => ({
      code, stdout: JSON.stringify({ ok: code === 0, data, error }), stderr: "",
    });
    const commit = (n: number, message: string) => ({
      hash: `hash${n}`, short: `h${n}`, message, timestamp: "2026-12-19T10:00:00+00:00", tags: [], metrics: {},
    });
    const answer = (argv: string[]) => {
      const [name, second] = argv;
      if (name === "edition") return envelope({ edition: "lite" });
      if (name === "init") initialized = true;
      if (name === "status" && !initialized) return envelope(null, 10, { code: "not_a_repo", message: "no repository" });
      if (name === "status")
        return envelope({ branch: "main", staged, removed: [], modified: [], deleted: [], queued: 0,
          untracked: commits.length || staged.length ? [] : ["model.bin"] });
      if (name === "add") staged = ["model.bin"];
      if (name === "commit") {
        commits = [commit(commits.length + 2, "second"), commit(commits.length + 1, "first")];
        staged = [];
      }
      if (name === "log") return envelope({ commits });
      if (name === "branch" && !second) return envelope({ branches });
      if (name === "branch") branches = [...branches, { name: second, current: false }];
      if (name === "checkout") branches = branches.map((b) => ({ ...b, current: b.name === argv[argv.length - 1] }));
      if (name === "tag") return envelope({ tags: [] });
      if (name === "remote" && second === "list") return envelope({ remotes });
      if (name === "remote") remotes = [{ name: argv[2], url: argv[3] }];
      if (name === "diff")
        return envelope({ artifacts: [{ path: "model.bin", status: "modified", size_before: 1, size_after: 2,
          stored_new_bytes: 1, reused_pct: 0.5 }] });
      return envelope({ done: argv.join(" ") });
    };
    Object.assign(window, {
      __ran: ran,
      __TAURI_INTERNALS__: {
        invoke: async (command: string, args: { argv?: string[] }) => {
          if (command !== "av_run") return command === "plugin:dialog|open" ? "C:/demo" : null;
          ran.push(args.argv!.join(" "));
          return answer(args.argv!);
        },
      },
    });
  });

  await page.goto("/repo");
  await page.getByRole("button", { name: "Browse…" }).click();
  await page.getByRole("button", { name: "Initialize repository here" }).click();
  await page.getByRole("button", { name: "Add model.bin" }).click();
  await page.getByLabel("Commit message").fill("first");
  await page.getByLabel("Metric name 1").fill("val_loss");
  await page.getByLabel("Metric value 1").fill("0.03");
  await page.getByRole("button", { name: "Commit", exact: true }).click();
  await page.getByRole("tab", { name: "Branches" }).click();
  await page.getByLabel("New branch name").fill("exp");
  await page.getByRole("button", { name: "Create branch" }).click();
  await page.getByRole("button", { name: "Switch to exp" }).click();
  await page.getByRole("tab", { name: "History" }).click();
  await page.getByLabel("Select h2").check();
  await page.getByLabel("Select h1").check();
  await page.getByRole("button", { name: "Compare the two selected" }).click();
  await expect(page.getByLabel("Comparison")).toContainText("model.bin");
  await page.getByLabel("Select h2").uncheck();
  await page.getByRole("button", { name: "Restore from the selected commit" }).click();
  await page.getByRole("tab", { name: "Sync" }).click();
  await page.getByLabel("Remote URL").fill("https://registry.example.com");
  await page.getByRole("button", { name: "Save remote" }).click();
  await page.getByRole("button", { name: "Push", exact: true }).click();
  await page.getByRole("tab", { name: "Maintenance" }).click();
  await page.getByRole("button", { name: "Verify repository" }).click();

  const ran = await page.evaluate(() => (window as unknown as { __ran: string[] }).__ran);
  for (const expected of ["init --mode=local --yes --no-repl", "add -- model.bin", "commit --message=first --metric val_loss=0.03",
    "branch exp", "checkout exp", "diff hash1 hash2", "restore --source=hash1 -- .",
    "remote add origin https://registry.example.com", "push", "fsck"]) {
    expect(ran).toContain(expected);
  }
});
