#!/usr/bin/env python3
"""Generates the GitHub wiki from the repository's docs, so the wiki never holds anything the repo does not.

`python scripts/build_wiki.py --out DIR` writes Home, one page per topic, a generated Phase-Log and Known-Problems,
and `_Sidebar.md` / `_Footer.md`. The release workflow clones the wiki repository, runs this into it and pushes."""
from __future__ import annotations

import argparse
import posixpath
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_site  # noqa: E402  (shares the CHANGELOG / Probleme parsers with the site)

SITE = "https://leon1706-lol.github.io/Aether-Vault"
REPO_BLOB = "https://github.com/leon1706-lol/Aether-Vault/blob/master"

# wiki page -> (title, repo-relative source). Pages with no source are generated below.
PAGES: dict[str, tuple[str, str]] = {
    "AV-Lite": ("AV Lite", "docs/lite/index.md"),
    "Installation": ("Installation", "docs/getting-started/install.md"),
    "Quickstart": ("Quickstart", "docs/getting-started/15-minute-path.md"),
    "CLI-Overview": ("CLI overview", "docs/reference/cli.md"),
    "Agents-and-SDK": ("Agents and the SDK", "docs/agents/for-agents.md"),
    "RSI-Loop": ("The RSI loop", "docs/agents/rsi-operator-guide.md"),
    "Research-Toolkit": ("Research toolkit", "docs/guide/research-toolkit.md"),
    "Migration": ("Migration and integrations", "docs/integrations/index.md"),
    "Docker-and-Deployment": ("Docker and deployment", "docker/README.md"),
    "Desktop-App": ("Desktop app", "desktop/README.md"),
    "Benchmarks": ("Benchmarks", "development/BENCHMARKS.md"),
    "Architecture": ("Architecture", "docs/guide/architecture.md"),
    "Troubleshooting": ("Troubleshooting", "docs/operations/support.md"),
}
SIDEBAR_ORDER = ["Home", *PAGES, "FAQ", "Phase-Log", "Known-Problems"]

FAQ = [
    ("What is AV Lite?", "The local-first edition: versioning on your own computer, with no server or account (`pip install aether-vault-lite`)."),
    ("Is it free?", "Free for noncommercial use under PolyForm Noncommercial 1.0.0; commercial use needs a license."),
    ("Does it work offline?", "Yes. Commits are local; pushes are queued in `.av/pending_push` and drained by `av push`."),
    ("Does my data leave my machine?", "Not with AV Lite unless you add a remote. A remote is a registry you run or one you sign up for; there is no telemetry."),
    ("Which systems does it run on?", "Windows, macOS and Linux, Python 3.10 to 3.14."),
    ("I found a bug.", "Open an issue on GitHub; fixed and open problems are listed on [Known-Problems](Known-Problems)."),
]

_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)(\s+\"[^\"]*\")?\)")
_FACT = re.compile(r"<!--fact:[\w.]+-->(.*?)<!--/fact-->", re.S)
_WIKI_PAGE = {src: name for name, (_, src) in PAGES.items()}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def rewrite_links(text: str, source: str) -> str:
    """Relative links become wiki links (for pages that are in the wiki) or links to the docs site or the repository."""
    base = posixpath.dirname(source)

    def fix(match: re.Match) -> str:
        label, target = match.group(1), match.group(2)
        if re.match(r"[a-z][a-z0-9+.-]*:|#|mailto:", target):
            return match.group(0)
        path, _, anchor = target.partition("#")
        resolved = posixpath.normpath(posixpath.join(base, path))
        suffix = f"#{anchor}" if anchor else ""
        if resolved in _WIKI_PAGE:
            return f"[{label}]({_WIKI_PAGE[resolved]}{suffix})"
        if resolved.startswith("docs/") and resolved.endswith(".md"):
            page = resolved[len("docs/"):-3]
            page = page[:-len("/index")] if page.endswith("/index") else ("" if page == "index" else page)
            return f"[{label}]({SITE}/docs/{page}/{suffix})" if page else f"[{label}]({SITE}/docs/{suffix})"
        return f"[{label}]({REPO_BLOB}/{resolved}{suffix})"

    return _LINK.sub(fix, text)


def render_doc(name: str, title: str, source: str, root: Path) -> str:
    body = _FACT.sub(lambda m: m.group(1), read(root / source))
    body = re.sub(r"\A# .*\n+", "", body)
    return f"# {title}\n\n{rewrite_links(body, source).strip()}\n"


def render_home(version: str, root: Path) -> str:
    links = "\n".join(f"- [{PAGES[n][0]}]({n})" for n in PAGES)
    return (f"# Aether-Vault\n\nVersion control for ML artifacts: content-addressed storage for model checkpoints, datasets and "
            f"training runs, built for autonomous training loops. Works offline, queues pushes, speaks JSON.\n\n"
            f"**Current release: {version}** · [Site]({SITE}) · [Documentation]({SITE}/docs/) · "
            f"[Changelog]({SITE}/changelog.html) · [Repository](https://github.com/leon1706-lol/Aether-Vault)\n\n"
            f"New: [AV Lite](AV-Lite), local-first, no server.\n\n"
            f"## Pages\n\n{links}\n- [FAQ](FAQ)\n- [Phase log](Phase-Log)\n- [Known problems](Known-Problems)\n")


def render_phase_log(root: Path) -> str:
    out = ["# Phase log\n", "One section per release, newest first.\n"]
    for release in build_site.parse_changelog(read(root / "development" / "CHANGELOG.md")):
        heading = f"## {release['version']}" + (f" — {release['date']}" if release["date"] else "") + f" · {release['phase']}"
        out.append(heading + "\n")
        if release["summary"]:
            out.append(release["summary"] + "\n")
        for name in ("Added", "Changed", "Fixed"):
            bullets = release["sections"].get(name)
            if bullets:
                out.append(f"### {name}\n\n" + "\n".join(f"- {b}" for b in bullets) + "\n")
    return "\n".join(out)


def render_problems(root: Path) -> str:
    problems = build_site.parse_problems(read(root / "development" / "Probleme.md"))
    pending = [p for p in problems if build_site.status_class(p["status"]) != "fixed"]
    lines = ["# Known problems\n", f"{len(problems)} problems are on record; {len(pending)} are not fully fixed. "
             f"Details: [Probleme.md]({REPO_BLOB}/development/Probleme.md).\n"]
    if pending:
        lines.append("## Not fully fixed\n")
        lines += [f"- **#{p['number']}** {p['title']} — {p['status']}" for p in pending]
        lines.append("")
    lines.append("## Recent\n")
    lines += [f"- **#{p['number']}** {p['title']} — {p['status']}" for p in problems[:15]]
    return "\n".join(lines) + "\n"


def render_faq() -> str:
    return "# FAQ\n\n" + "\n\n".join(f"**{q}**\n{a}" for q, a in FAQ) + "\n"


def render_sidebar() -> str:
    return "**Aether-Vault**\n\n" + "\n".join(f"- [{name.replace('-', ' ')}]({name})" for name in SIDEBAR_ORDER) + "\n"


def build(out: Path, root: Path = ROOT, version: str | None = None) -> list[str]:
    version = version or build_site.project_version(root)
    pages = {"Home": render_home(version, root), "FAQ": render_faq(), "Phase-Log": render_phase_log(root),
             "Known-Problems": render_problems(root), "_Sidebar": render_sidebar(),
             "_Footer": f"Generated from {version}. Edit the repository, not the wiki: changes here are overwritten.\n"}
    for name, (title, source) in PAGES.items():
        pages[name] = render_doc(name, title, source, root)
    out.mkdir(parents=True, exist_ok=True)
    for name, content in pages.items():
        (out / f"{name}.md").write_bytes(content.encode("utf-8"))
    return sorted(f"{name}.md" for name in pages)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="directory to write the pages into (a wiki clone)")
    parser.add_argument("--version", help="version label (default: newest CHANGELOG release)")
    args = parser.parse_args(argv)
    print(f"wrote {len(build(Path(args.out), version=args.version))} pages to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
