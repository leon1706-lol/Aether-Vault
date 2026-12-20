// Which edition the `av` on this computer is: AV Lite (local repositories) or AV Main (registry and dashboard).
import { runArgv } from "@/lib/cli";
import { EDITION_STORAGE_KEY } from "@/lib/config";

export type Edition = "lite" | "main";

/** Asks `av`, remembers the answer; null when `av` can't say (not installed, or older than 1.14). */
export async function detectEdition(): Promise<Edition | null> {
  const result = await runArgv(["edition"], "");
  const edition = (result.data as { edition?: string } | null)?.edition;
  if (!result.ok || (edition !== "lite" && edition !== "main")) return null;
  window.localStorage.setItem(EDITION_STORAGE_KEY, edition);
  return edition;
}
