"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { COMMANDS, REPO_STORAGE_KEY, SECTIONS, commandName, findCommand, runArgv, searchCommands, type Result } from "@/lib/cli";
import { announceVault } from "@/lib/recent";
import { isDesktop, isLite } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { pickFolder } from "@/lib/tauri";
import { CommandForm, ResultView } from "@/components/CommandForm";
import { WorkPanel } from "@/components/WorkPanel";
import { Page } from "@/components/Page";
import { Panel } from "@/ui/Panel";
import { EmptyState } from "@/ui/States";

/** What each area shows at a press of a button, without filling a form. */
const OVERVIEWS: Record<string, string[]> = {
  Runs: ["run list", "sweep list", "lineage show"],
  Policies: ["policy list", "review list", "critique list", "freeze status", "canary status"],
  "Improvement loop": ["improver list", "eval list", "task list", "blackboard list"],
  Team: ["auth status", "tenant list", "user list", "role list", "token list", "comment list", "alerts list"],
  "Cloud and billing": ["cloud status", "billing status", "trial status", "license show", "storage status", "support ticket list", "trash list"],
  Operations: ["backend status", "daemon status", "webhooks list", "audit list", "audit verify"],
  Research: [],
};

function Commands() {
  const params = useSearchParams();
  const asked = findCommand(params.get("cmd") ?? "");
  const [section, setSection] = useState(asked?.section ?? params.get("group") ?? SECTIONS[0]);
  const [selected, setSelected] = useState(asked ? commandName(asked) : "");
  const [search, setSearch] = useState("");
  const [repo, setRepo] = useState("");
  const desktop = useClientValue(isDesktop, false);
  const lite = useClientValue(isLite, false);
  useEffect(() => setRepo(window.localStorage.getItem(REPO_STORAGE_KEY) ?? ""), []);
  const [overview, setOverview] = useState<{ name: string; result: Result } | null>(null);

  if (!desktop) {
    return (
      <Page title="Commands" nav={section === "Policies" && !search ? "policies" : "commands"}>
        <EmptyState title="The command screen is part of the desktop app" hint="In a browser, use the av command line tool." />
      </Page>
    );
  }

  function choose(folder: string) {
    setRepo(folder);
    window.localStorage.setItem(REPO_STORAGE_KEY, folder);
    announceVault();
  }

  // AV Lite lists only what it has: no tabs, buttons or entries for AV Main.
  const available = lite ? COMMANDS.filter((c) => c.edition !== "main") : COMMANDS;
  const sections = SECTIONS.filter((name) => available.some((c) => c.section === name));
  const overviews = (OVERVIEWS[section] ?? []).filter((name) => available.some((c) => commandName(c) === name));

  async function show(name: string) {
    setOverview({ name, result: await runArgv(name.split(" "), repo) });
  }

  const list = search ? searchCommands(search, available) : available.filter((c) => c.section === section);
  const command = findCommand(selected);

  return (
    <Page title="Commands" nav={section === "Policies" && !search ? "policies" : "commands"}>
      <Panel title="Repository">
        <div className="button-row">
          <input aria-label="Repository folder" value={repo} placeholder="Folder of the repository"
            onChange={(e) => choose(e.target.value)} style={{ flex: 1, minWidth: 220 }} />
          <button type="button" className="btn btn-ghost"
            onClick={async () => {
              const folder = await pickFolder();
              if (folder) choose(folder);
            }}>
            Browse…
          </button>
        </div>
      </Panel>

      <div className="tab-bar" role="tablist">
        {sections.map((name) => (
          <button key={name} role="tab" type="button" aria-selected={name === section}
            className={`tab-btn${name === section ? " active" : ""}`}
            onClick={() => {
              setSection(name);
              setSelected("");
              setOverview(null);
              setSearch("");
            }}>
            {name}
          </button>
        ))}
      </div>

      {section === "Work" && !search && !selected && (
        <Panel title="Work">
          <WorkPanel repo={repo} />
        </Panel>
      )}
      {!!overviews.length && !search && !selected && (
        <Panel title={`${section}: at a glance`}>
          <div className="button-row">
            {overviews.map((name) => (
              <button key={name} type="button" className="btn btn-ghost" onClick={() => show(name)}>
                {name}
              </button>
            ))}
          </div>
          {overview && (
            <div aria-label={overview.name}>
              <ResultView result={overview.result} />
            </div>
          )}
        </Panel>
      )}

      <div className="command-columns">
        <div className="card screen-section">
          <input aria-label="Search commands" placeholder="Search all commands…" value={search}
            onChange={(e) => setSearch(e.target.value)} />
          <ul>
            {list.map((c) => (
              <li key={commandName(c)}>
                <button type="button" aria-current={commandName(c) === selected}
                  onClick={() => setSelected(commandName(c))}>
                  {commandName(c)}
                </button>
              </li>
            ))}
          </ul>
        </div>
        {command ? <CommandForm key={commandName(command)} command={command} repo={repo} /> : (
          <Panel title="Choose a command">
            <p className="muted">Pick one from the list, or press Ctrl+K anywhere.</p>
          </Panel>
        )}
      </div>
    </Page>
  );
}

export default function CommandsPage() {
  return (
    <Suspense fallback={<EmptyState title="Loading…" />}>
      <Commands />
    </Suspense>
  );
}
