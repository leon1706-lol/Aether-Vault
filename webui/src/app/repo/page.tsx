"use client";

import { useCallback, useEffect, useState } from "react";
import { REFRESH_EVENT } from "@/components/AppShell";
import { REPO_STORAGE_KEY, runArgv, type Result } from "@/lib/cli";
import { recentRepos, rememberRepo } from "@/lib/recent";
import { isDesktop, isLite } from "@/lib/config";
import { useClientValue } from "@/hooks/useClientValue";
import { pickFolder } from "@/lib/tauri";
import { Page, Section, SubNav } from "@/components/ui";
import { EmptyState } from "@/components/States";
import { ResultView } from "@/components/CommandForm";
import { MainUpgrade } from "@/components/repo/MainUpgrade";
import { useRepo } from "@/components/repo/useRepo";
import { Changes, type Status } from "@/components/repo/Changes";
import { History, PAGE, type Commit } from "@/components/repo/History";
import { Branches, type Branch } from "@/components/repo/Branches";
import { Sync, type Remote } from "@/components/repo/Sync";
import { Maintenance } from "@/components/repo/Maintenance";

const VIEWS = [
  ["changes", "Changes"],
  ["history", "History"],
  ["branches", "Branches"],
  ["sync", "Sync"],
  ["maintenance", "Maintenance"],
] as const;
type View = (typeof VIEWS)[number][0];

interface Loaded {
  status: Status;
  commits: Commit[];
  branches: Branch[];
  tags: string[];
  remotes: Remote[];
}

/** The list under `key` of an answer, or none when the command failed. */
const listed = <T,>(result: Result, key: string): T[] => (result.data as Record<string, T[]> | null)?.[key] ?? [];

async function load(repo: string, limit: number): Promise<{ loaded?: Loaded; failed?: Result }> {
  const status = await runArgv(["status"], repo);
  if (!status.ok) return { failed: status };
  const [log, branch, tags, remotes] = await Promise.all(
    [["log", `--limit=${limit}`], ["branch"], ["tag", "list"], ["remote", "list"]].map((argv) => runArgv(argv, repo))
  );
  return {
    loaded: {
      status: status.data as Status,
      commits: listed<Commit>(log, "commits"),
      branches: listed<Branch>(branch, "branches"),
      tags: listed<{ name: string }>(tags, "tags").map((t) => t.name),
      remotes: listed<Remote>(remotes, "remotes"),
    },
  };
}

/** One local folder, the whole everyday workflow, no terminal. */
// AV Lite's sidebar entries for these views lead here, so they are the ones to mark.
const LITE_NAV: Partial<Record<View, string>> = { history: "commits", branches: "branches", maintenance: "storage" };

export default function RepositoryPage() {
  const desktop = useClientValue(isDesktop, false);
  const lite = useClientValue(isLite, false);
  const [repo, setRepo] = useState("");
  const [folder, setFolder] = useState("");
  const [folders, setFolders] = useState<string[]>([]);
  const [state, setState] = useState<Awaited<ReturnType<typeof load>>>({});
  const [limit, setLimit] = useState(PAGE);
  const [round, setRound] = useState(0);
  const [view, setView] = useState<View>("changes");
  const changed = useCallback(() => setRound((n) => n + 1), []);
  const { run, result, busy } = useRepo(repo, changed);

  const open = useCallback((path: string) => {
    const chosen = path.trim();
    if (!chosen) return;
    setFolders(rememberRepo(chosen));
    setFolder(chosen);
    setState({});
    setRepo(chosen);
    changed(); // the same folder again must load again
  }, [changed]);

  useEffect(() => {
    setFolders(recentRepos());
    const asked = new URLSearchParams(window.location.search).get("view");
    const found = VIEWS.find(([id]) => id === asked);
    if (found) setView(found[0]);
    const last = window.localStorage.getItem(REPO_STORAGE_KEY);
    if (last && isDesktop()) open(last);
  }, [open]);

  // Files change outside the app: read the folder again on Refresh and on coming back to the window.
  useEffect(() => {
    const reread = (event: Event) => {
      event.preventDefault();
      changed();
    };
    window.addEventListener(REFRESH_EVENT, reread);
    window.addEventListener("focus", changed);
    return () => {
      window.removeEventListener(REFRESH_EVENT, reread);
      window.removeEventListener("focus", changed);
    };
  }, [changed]);

  function select(next: View) {
    setView(next);
    window.history.replaceState(null, "", `?view=${next}`);
  }

  useEffect(() => {
    if (!repo) return;
    let current = true;
    load(repo, limit).then((next) => current && setState(next));
    return () => {
      current = false;
    };
  }, [repo, limit, round]);

  if (!desktop) {
    return (
      <Page title="Repository" nav="repository">
        <EmptyState title="The repository screen is part of the desktop app" hint="In a browser, use the av command line tool." />
      </Page>
    );
  }

  const { loaded, failed } = state;
  const dirty = !!loaded && [loaded.status.staged, loaded.status.modified, loaded.status.deleted, loaded.status.removed].some((l) => l.length > 0);

  return (
    <Page title="Repository" nav={(lite && LITE_NAV[view]) || "repository"} description="One local folder: changes, history, branches, remotes and upkeep.">
      <Section title="Folder">
        <div className="button-row">
          <input aria-label="Repository folder" value={folder} placeholder="Folder of the repository"
            onChange={(e) => setFolder(e.target.value)} onKeyDown={(e) => e.key === "Enter" && open(folder)}
            style={{ flex: 1, minWidth: 220 }} />
          <button type="button" className="btn btn-ghost" onClick={() => open(folder)}>Open</button>
          <button type="button" className="btn btn-ghost" onClick={async () => open((await pickFolder()) ?? "")}>Browse…</button>
        </div>
        {folders.length > 0 && (
          <p aria-label="Recent folders">
            {folders.map((f) => (
              <button key={f} type="button" className="btn btn-ghost" onClick={() => open(f)}>{f}</button>
            ))}
          </p>
        )}
      </Section>

      {!repo && <EmptyState title="Open a folder" hint="Any folder with your models, data or code." />}
      {repo && !loaded && !failed && <EmptyState title="Loading…" />}
      {failed && (
        <Section title="This folder">
          {failed.code === 10 ? (
            <>
              <p>There is no Aether Vault repository here yet.</p>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => run(["init", "--mode=local", "--yes", "--no-repl"])}>
                Initialize repository here
              </button>
            </>
          ) : <ResultView result={failed} />}
        </Section>
      )}
      {loaded && (
        <>
          <p className="muted">On branch <strong>{loaded.status.branch}</strong>{busy && " · working…"}</p>
          <SubNav label="Repository views" views={VIEWS} value={view} onChange={select} />
          {result && <ResultView result={result} />}
          {/* Every view stays mounted, so typed text and an open merge survive switching. */}
          <div hidden={view !== "changes"}><Changes repo={repo} run={run} status={loaded.status} busy={busy} /></div>
          <div hidden={view !== "history"}>
            <History repo={repo} run={run} commits={loaded.commits} more={() => setLimit((n) => n + PAGE)} />
          </div>
          <div hidden={view !== "branches"}>
            <Branches run={run} branches={loaded.branches} tags={loaded.tags} dirty={dirty} />
          </div>
          <div hidden={view !== "sync"}><Sync run={run} remotes={loaded.remotes} queued={loaded.status.queued} /></div>
          <div hidden={view !== "maintenance"}><Maintenance repo={repo} run={run} /></div>
        </>
      )}
      {lite && <MainUpgrade />}
    </Page>
  );
}
