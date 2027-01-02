"use client";

import { useEffect, useState } from "react";
import { commandName, COMMANDS, searchCommands } from "@/lib/cli";
import { fetchProjects, type Project } from "@/areas/vault/data";
import { isDesktop, isLite } from "@/lib/config";
import { navFor } from "@/lib/navigation";
import { folderName, recentRepos, rememberRepo, selectProject } from "@/lib/recent";
import { PALETTE_EVENT } from "@/components/AppShell";

interface Entry {
  key: string;
  label: React.ReactNode;
  hint: string;
  text: string;
  open: () => void;
}

/** Ctrl+K (⌘K): find a screen, a vault or (on the desktop) any command. */
export function CommandPalette({ go = (url: string) => window.location.assign(url) }: { go?: (url: string) => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [at, setAt] = useState(0);
  const [projects, setProjects] = useState<Project[]>([]);

  useEffect(() => {
    const show = (toggle: boolean) => {
      setText("");
      setAt(0);
      setOpen((was) => !toggle || !was);
    };
    function onKey(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        show(true);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    }
    const onAsk = () => show(false);
    window.addEventListener("keydown", onKey);
    window.addEventListener(PALETTE_EVENT, onAsk);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(PALETTE_EVENT, onAsk);
    };
  }, []);

  useEffect(() => {
    if (!open || isLite()) return;
    // Without a registry (or signed out) the palette still offers everything else.
    fetchProjects().then(setProjects, () => setProjects([]));
  }, [open]);

  if (!open) return null;

  const desktop = isDesktop();
  const lite = isLite();
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const matches = (entry: Entry) => words.every((w) => entry.text.toLowerCase().includes(w));
  const to = (url: string) => () => go(url);

  const places: Entry[] = navFor({ desktop, lite, admin: false })
    .filter((item) => item.id !== "docs")
    .map((item) => ({ key: `nav-${item.id}`, label: item.label, hint: item.group === "Bottom" ? "Go to" : item.group, text: item.label, open: to(item.href) }));
  const folders: Entry[] = (desktop ? recentRepos() : []).map((path) => ({
    key: `folder-${path}`,
    label: folderName(path),
    hint: `Local vault · ${path}`,
    text: `vault ${path}`,
    open: () => {
      rememberRepo(path);
      go("/repo");
    },
  }));
  const registry: Entry[] = (lite ? [] : projects).map((project) => ({
    key: `project-${project.project_id}`,
    label: project.project_name,
    hint: "Registry project",
    text: `vault project ${project.project_name}`,
    open: () => {
      selectProject(project);
      go("/");
    },
  }));
  const available = desktop ? COMMANDS.filter((c) => !lite || c.edition !== "main") : [];
  const commands: Entry[] = searchCommands(text, available).slice(0, 12).map((c) => ({
    key: commandName(c),
    label: <code>av {commandName(c)}</code>,
    hint: c.help,
    text: commandName(c),
    open: to(`/commands?cmd=${encodeURIComponent(commandName(c))}`),
  }));
  // With nothing typed only the screens are listed; a command typed by its exact name comes first.
  const exact = commands.filter((c) => c.text === words.join(" "));
  const found = words.length
    ? [...exact, ...places.filter(matches), ...folders.filter(matches), ...registry.filter(matches), ...commands.filter((c) => !exact.includes(c))]
    : places;

  const choose = (entry: Entry | undefined) => {
    if (!entry) return;
    setOpen(false);
    entry.open();
  };

  return (
    <div className="overlay" role="dialog" aria-label="Command palette"
      // Only a press that starts on the backdrop closes it; dragging a selection out of the box does not.
      onMouseDown={(e) => e.target === e.currentTarget && setOpen(false)}>
      <form
        className="card palette"
        onSubmit={(e) => {
          e.preventDefault();
          choose(found[at]);
        }}
      >
        <input autoFocus aria-label="Search commands" placeholder={desktop ? "Search screens, vaults and commands…" : "Search screens and projects…"}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setAt(0);
          }}
          onKeyDown={(e) => {
            if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
            e.preventDefault();
            setAt((was) => Math.min(Math.max(was + (e.key === "ArrowDown" ? 1 : -1), 0), found.length - 1));
          }} />
        <ul>
          {found.map((entry, i) => (
            <li key={entry.key}>
              <button type="button" aria-current={i === at} onClick={() => choose(entry)}>
                {entry.label}
                <small>{entry.hint}</small>
              </button>
            </li>
          ))}
        </ul>
        {!found.length && <p className="muted">Nothing matches.</p>}
      </form>
    </div>
  );
}
