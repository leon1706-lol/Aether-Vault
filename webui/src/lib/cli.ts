// The CLI as data (generated: `python scripts/build_cli_manifest.py`) and how a filled form becomes an argument list.
import manifest from "@/lib/cliManifest.json";
import { sessionToken } from "@/lib/session";
import { apiBase } from "@/lib/config";
import { invoke } from "@/lib/tauri";

export interface Param {
  name: string;
  kind: "option" | "argument";
  type: "text" | "int" | "float" | "path" | "flag" | "choice";
  required: boolean;
  multiple: boolean;
  flag?: string;
  help?: string;
  choices?: string[];
}

export interface Command {
  path: string[];
  help: string;
  params: Param[];
  destructive: boolean;
  bridge: boolean;
  section: string | null;
  edition?: "lite" | "main";
}

export const SECTIONS: string[] = manifest.sections;
export const COMMANDS = (manifest.commands as unknown as Command[]).filter((c) => c.bridge);

export const commandName = (c: Command) => c.path.join(" ");
export const findCommand = (name: string) => COMMANDS.find((c) => commandName(c) === name);

export function searchCommands(text: string, list: Command[] = COMMANDS): Command[] {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  // The command someone typed comes first, then names that start with it, then names, then help texts.
  const query = words.join(" ");
  const rank = (c: Command) => {
    const name = commandName(c);
    if (name === query) return 0;
    if (name.startsWith(query)) return 1;
    return words.every((w) => name.includes(w)) ? 2 : 3;
  };
  return list
    .filter((c) => words.every((w) => `${commandName(c)} ${c.help}`.toLowerCase().includes(w)))
    .sort((a, b) => rank(a) - rank(b));
}

export type Values = Record<string, string | boolean>;

export function buildArgv(command: Command, values: Values): string[] {
  const options: string[] = [];
  const positional: string[] = [];
  for (const param of command.params) {
    const value = values[param.name];
    if (param.type === "flag") {
      if (value === true) options.push(param.flag as string);
      continue;
    }
    const entries = String(value ?? "")
      .split(param.multiple ? "\n" : /$^/)
      .map((v) => v.trim())
      .filter(Boolean);
    for (const entry of entries) {
      if (param.kind === "option") options.push(`${param.flag}=${entry}`);
      else positional.push(entry);
    }
  }
  // A value starting with "-" must not be read as an option.
  const separator = positional.some((p) => p.startsWith("-")) ? ["--"] : [];
  return [...command.path, ...options, ...separator, ...positional];
}

export const missingRequired = (command: Command, values: Values) =>
  command.params.filter((p) => p.required && p.type !== "flag" && !String(values[p.name] ?? "").trim()).map((p) => p.name);

export interface Result {
  ok: boolean;
  data: unknown;
  error: string | null;
  code: number | null;
  missing?: boolean;
  cancelled?: boolean;
  /** `error.data` of a failed envelope: conflicting paths, corrupt objects and the like. */
  detail?: unknown;
}

interface Raw {
  code?: number | null;
  stdout?: string;
  stderr?: string;
  error?: string;
  cancelled?: boolean;
}

export function parseResult(raw: Raw): Result {
  const failed = (error: string, extra: Partial<Result> = {}): Result => ({
    ok: false,
    data: null,
    error,
    code: raw.code ?? null,
    ...extra,
  });
  if (raw.cancelled) return failed("Cancelled.", { cancelled: true });
  if (raw.error === "av_not_found") return failed("The av command line tool is not installed.", { missing: true });
  if (raw.error) return failed(raw.error);
  const stdout = (raw.stdout ?? "").trim();
  for (const text of [stdout, stdout.split("\n").pop() ?? ""]) {
    try {
      const envelope = JSON.parse(text);
      const error = envelope.error ? `${envelope.error.code}: ${envelope.error.message}` : null;
      return { ok: envelope.ok === true, data: envelope.data, error, code: raw.code ?? null, detail: envelope.error?.data };
    } catch {
      // not an envelope on its own; try the last line
    }
  }
  return raw.code === 0
    ? { ok: true, data: stdout, error: null, code: 0 }
    : failed((raw.stderr ?? "").trim() || stdout || "the command failed");
}

export async function runArgv(argv: string[], cwd: string, env: Record<string, string> = {}): Promise<Result> {
  const token = sessionToken();
  const session: Record<string, string> = token ? { AV_ACCESS_TOKEN: token, AV_ACCESS_TOKEN_URL: apiBase() } : {};
  try {
    return parseResult(await invoke<Raw>("av_run", { argv, cwd, env: { ...session, ...env } }));
  } catch (e) {
    return { ok: false, data: null, error: e instanceof Error ? e.message : String(e), code: null };
  }
}

export const REPO_STORAGE_KEY = "av.repo";
