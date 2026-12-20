// `av` as a table of answers keyed by the start of the command line; every call is recorded.
import { desktop, envelope } from "./helpers";

export type AvReply = ReturnType<typeof envelope> | { cancelled: true } | { error: string };

export function fakeAv(
  table: Record<string, AvReply | ((argv: string[], cwd: string) => AvReply)> = {},
  other: Record<string, unknown> = {}
) {
  const ran: string[] = [];
  desktop({
    ...other,
    av_run: (args: Record<string, unknown>) => {
      const { argv, cwd } = args as { argv: string[]; cwd: string };
      const line = argv.join(" ");
      ran.push(line);
      // The longest matching start wins, so "stash list" beats "stash".
      const key = Object.keys(table).filter((k) => line === k || line.startsWith(`${k} `)).sort((a, b) => b.length - a.length)[0];
      const reply = key === undefined ? envelope({}) : table[key];
      return typeof reply === "function" ? reply(argv, cwd) : reply;
    },
  });
  return ran;
}

/** The open folder is linked to the registry project `p1`, on branch main. */
export function openVault(table: Parameters<typeof fakeAv>[0] = {}) {
  window.localStorage.setItem("av.repo", "C:/work/vision");
  return fakeAv({
    config: envelope({ project_id: "p1", project_name: "vision", remote_url: "http://r", author: "me", compression: "off" }),
    branch: envelope({ branches: [{ name: "main", current: true }] }),
    ...table,
  });
}
