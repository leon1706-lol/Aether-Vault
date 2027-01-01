// What the Driver screen reads, all through `av --output json`.
import { runArgv } from "@/lib/cli";

export interface DriverStatus {
  phase: "not_installed" | "inactive" | "active";
  off: boolean;
  modules: string[];
  version?: string;
  profile?: string;
  limits?: Record<string, number>;
  settings?: Record<string, string | boolean>;
  running: boolean;
  filesystem?: Record<string, boolean>;
  safe_mode?: { safe: boolean; reason?: string };
  core?: { running: string; why: string };
}

export interface DriverModule {
  name: string;
  title: string;
  required: boolean;
  enabled: boolean;
}

export interface Unsent {
  local?: number;
  unsent_commits?: number;
}

export interface MountRecord {
  id: string;
  path: string;
  name?: string;
  repo?: string;
  ref?: string;
  commit?: string;
  mode?: string;
  adapter?: string;
  guarantee?: string;
  open_files?: number;
  state?: string;
  writeback_status?: Unsent;
}

export type Situation = "missing" | "off" | "idle" | "working";

/** The four states of the screen. */
export function situation(status: DriverStatus): Situation {
  if (status.phase !== "active") return status.off ? "off" : "missing";
  if (status.off) return "off";
  return status.running ? "working" : "idle";
}

export const SITUATION_TEXT: Record<Situation, string> = {
  missing: "AV Driver is not enabled. It can show any version of your data as an ordinary folder.",
  off: "Off. Uses no memory.",
  idle: "On. Starts when you open a mounted version.",
  working: "Working.",
};

/** The data of a command, or an error with its message. */
export async function ask<T>(argv: string[]): Promise<T> {
  const result = await runArgv(argv, "");
  if (!result.ok) throw new Error(result.error ?? "the command failed");
  return result.data as T;
}

export const gigabytes = (bytes: number) => `${(bytes / 1024 ** 3).toFixed(1)} GB`;
