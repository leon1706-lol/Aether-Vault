"use client";

import { useEffect, useState } from "react";
import { commandName, searchCommands } from "@/lib/cli";
import { isDesktop } from "@/lib/config";

/** Ctrl+K (⌘K) in the desktop app: find any command and open its form. */
export function CommandPalette({ go = (url: string) => window.location.assign(url) }: { go?: (url: string) => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!isDesktop()) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setText("");
        setOpen((was) => !was);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  if (!open) return null;
  const found = searchCommands(text).slice(0, 12);
  const show = (name: string) => {
    setOpen(false);
    go(`/commands?cmd=${encodeURIComponent(name)}`);
  };

  return (
    <div className="overlay" role="dialog" aria-label="Command palette">
      <form
        className="card palette"
        onSubmit={(e) => {
          e.preventDefault();
          if (found[0]) show(commandName(found[0]));
        }}
      >
        <input autoFocus aria-label="Search commands" placeholder="Search commands…" value={text}
          onChange={(e) => setText(e.target.value)} />
        <ul>
          {found.map((c) => (
            <li key={commandName(c)}>
              <button type="button" onClick={() => show(commandName(c))}>
                <code>av {commandName(c)}</code>
                <small>{c.help}</small>
              </button>
            </li>
          ))}
        </ul>
      </form>
    </div>
  );
}
