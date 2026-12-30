// The app's destinations as data: the sidebar, the breadcrumb and the command palette all read this list.

export interface NavItem {
  id: string;
  label: string;
  group: string;
  href: string;
  /** A tab of the dashboard route: switches in place when that route is already open. */
  tab?: string;
  /** Needs the `av` bridge, so only the desktop app has it. */
  desktop?: boolean;
  /** Present in AV Lite, which opens `lite` instead of `href` when that is set. */
  inLite?: boolean;
  lite?: string;
  /** Only for accounts with a platform role. */
  admin?: boolean;
}

export const BOTTOM = "Bottom";

export const NAV: NavItem[] = [
  { id: "dashboard", label: "Overview", group: "Workspace", href: "/", tab: "dashboard", inLite: true },
  { id: "vaults", label: "Vaults", group: "Workspace", href: "/vaults", inLite: true },
  { id: "repository", label: "Repository", group: "Version control", href: "/repo", desktop: true, inLite: true },
  { id: "commits", label: "Versions", group: "Version control", href: "/?tab=commits", tab: "commits", inLite: true, lite: "/repo?view=history" },
  { id: "branches", label: "Branches", group: "Version control", href: "/?tab=branches", tab: "branches", inLite: true, lite: "/repo?view=branches" },
  { id: "storage", label: "Storage", group: "Version control", href: "/?tab=storage", tab: "storage", inLite: true, lite: "/repo?view=maintenance" },
  { id: "driver", label: "AV Driver", group: "Version control", href: "/driver", desktop: true, inLite: true },
  { id: "migrate", label: "Migrate", group: "Version control", href: "/migrate", inLite: true },
  { id: "models", label: "Models & Checkpoints", group: "Models", href: "/?tab=models", tab: "models" },
  { id: "weight-diff", label: "Weight Diff", group: "Models", href: "/?tab=weight-diff", tab: "weight-diff" },
  { id: "runs", label: "Runs", group: "Experiments", href: "/?tab=runs", tab: "runs" },
  { id: "metrics", label: "Metrics & Benchmarks", group: "Experiments", href: "/?tab=metrics", tab: "metrics" },
  { id: "lineage", label: "Lineage", group: "Experiments", href: "/?tab=lineage", tab: "lineage" },
  { id: "improver", label: "Improver", group: "Automation & quality", href: "/?tab=improver", tab: "improver" },
  { id: "regression", label: "Regression", group: "Automation & quality", href: "/?tab=regression", tab: "regression" },
  { id: "policies", label: "Policies & Reviews", group: "Automation & quality", href: "/commands?group=Policies", desktop: true },
  { id: "commands", label: "Commands", group: "Developer tools", href: "/commands", desktop: true, inLite: true },
  { id: "plugins", label: "Plugin Store", group: "Developer tools", href: "/plugins", inLite: true },
  { id: "docs", label: "API documentation", group: "Developer tools", href: "/docs" },
  { id: "account", label: "Account", group: BOTTOM, href: "/account" },
  { id: "settings", label: "Settings", group: BOTTOM, href: "/account?section=interface", inLite: true },
  { id: "admin", label: "Admin Console", group: BOTTOM, href: "/admin", admin: true },
];

export interface Audience {
  desktop: boolean;
  lite: boolean;
  admin: boolean;
}

/** What this person can use, with the addresses that apply to them. */
export function navFor({ desktop, lite, admin }: Audience): NavItem[] {
  return NAV.filter((item) => (desktop || !item.desktop) && (!lite || item.inLite) && (admin || !item.admin)).map(
    (item) => (lite && item.lite ? { ...item, href: item.lite, tab: undefined } : item)
  );
}

export const navItem = (id: string) => NAV.find((item) => item.id === id);

/** The dashboard route's `?tab=` values; `projects` is the old name of the Vaults view. */
export const TAB_TITLES: Record<string, string> = {
  ...Object.fromEntries(NAV.filter((item) => item.tab).map((item) => [item.tab, item.label])),
  projects: "Vaults",
};
