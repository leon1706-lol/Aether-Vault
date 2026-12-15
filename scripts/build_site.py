#!/usr/bin/env python3
"""Builds the aether-vault.app landing page, changelog and problems pages into a directory (default `site/`).

Everything comes from the repository: the version from `pyproject`/git, the numbers from `development/BENCHMARKS.md`
and the README benchmark table, the entries from `development/CHANGELOG.md` and `development/Probleme.md`.
The MkDocs site is built separately into `<out>/docs`."""
from __future__ import annotations

import argparse
import html
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEBSITE = ROOT / "website"
DOMAIN = "aether-vault.app"
REPO = "leon1706-lol/Aether-Vault"
REPO_URL = f"https://github.com/{REPO}"
DOWNLOAD = f"{REPO_URL}/releases/latest/download/"

_RELEASE = re.compile(r"^## (v[\dx.]+) — (\d{4}-\d{2}-\d{2}) · (.+)$|^## (v[\dx.]+) — (.+)$")
_HEADING = re.compile(r"^### (Added|Changed|Fixed)\s*$")
_PROBLEM = re.compile(r"^### (\d+)\. (.+)$", re.M)
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_BENCH_ROW = re.compile(r"^\|\s*(\d+)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*(.*?)\s*\|\s*$")
_FILE_VERSION = re.compile(r"^version\s*=\s*\"([^\"]+)\"", re.M)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def inline(text: str) -> str:
    """Escapes text, then turns `code`, **bold** and [links](url) into HTML."""
    out = html.escape(text, quote=False)
    out = _CODE.sub(lambda m: f"<code>{m.group(1)}</code>", out)
    out = _BOLD.sub(lambda m: f"<strong>{m.group(1)}</strong>", out)
    return _LINK.sub(lambda m: f'<a href="{m.group(2).replace(chr(34), "&quot;")}">{m.group(1)}</a>', out)


def parse_changelog(text: str) -> list[dict]:
    """Releases, newest first: version, date, phase, one-line summary, and bullets per Added/Changed/Fixed."""
    releases: list[dict] = []
    section = None
    for line in text.split("\n"):
        release = _RELEASE.match(line)
        if release:
            dated = release.group(1) is not None
            releases.append({"version": release.group(1 if dated else 4), "date": release.group(2) if dated else "",
                             "phase": release.group(3 if dated else 5), "summary": "", "sections": {}})
            section = None
            continue
        if not releases:
            continue
        heading = _HEADING.match(line)
        if heading:
            section = heading.group(1)
            releases[-1]["sections"][section] = []
        elif line.startswith("- ") and section:
            releases[-1]["sections"][section].append(line[2:].strip())
        elif line.strip() and not releases[-1]["summary"] and section is None and not line.startswith("#"):
            releases[-1]["summary"] = line.strip()
        elif line.startswith("  ") and section and releases[-1]["sections"][section]:
            releases[-1]["sections"][section][-1] += " " + line.strip()
    return releases


def parse_problems(text: str) -> list[dict]:
    problems: list[dict] = []
    for block in re.split(r"\n---\n", text):
        match = _PROBLEM.search(block)
        if not match:
            continue
        severity = re.search(r"\*\*Severity:\*\*\s*(.+?)\s*·\s*\*\*Status:\*\*\s*(.+)", block)
        fields = {name: " ".join(body.split()) for name, body in
                  re.findall(r"\*\*(Problem|Fix|Verification):\*\*\s*(.*?)(?=\n\*\*(?:Problem|Fix|Verification):|\Z)", block, re.S)}
        problems.append({"number": int(match.group(1)), "title": match.group(2).strip(),
                         "severity": severity.group(1) if severity else "", "status": severity.group(2) if severity else "",
                         **{key.lower(): fields.get(key, "") for key in ("Problem", "Fix", "Verification")}})
    return problems


def severity_class(severity: str) -> str:
    if "CI" in severity or "red CI" in severity:
        return "ci"
    number = re.match(r"(\d+)\s*/\s*10", severity)
    score = int(number.group(1)) if number else 0
    return "high" if score >= 7 else "medium" if score >= 4 else "low"


def status_class(status: str) -> str:
    for word in ("fixed", "partial", "closed"):
        if word in status:
            return word
    return "fixed"


def parse_benchmarks(readme: str) -> list[dict]:
    """The README's benchmark table: number, name, result against the best competitor, notes."""
    block = re.search(r"<!-- AV:BENCH_TABLE_START -->(.*?)<!-- AV:BENCH_TABLE_END -->", readme, re.S)
    rows = []
    for line in (block.group(1) if block else "").split("\n"):
        match = _BENCH_ROW.match(line)
        if match:
            rows.append({"number": match.group(1), "name": match.group(2), "result": match.group(3), "notes": match.group(4)})
    return rows


def headline_numbers(rows: list[dict]) -> dict[str, str]:
    """Hero figures taken from the table; a figure that is not in the table is left out rather than guessed."""
    figures: dict[str, str] = {}
    for row in rows:
        speed = re.search(r"~?([\d.]+)[–-]?[\d.]*x faster than Git LFS", row["result"])
        if row["number"] == "1" and speed:
            figures["hashing"] = f"{speed.group(1)}×"
        saved = re.search(r"\*\*(\d+)% smaller\*\*", row["result"])
        if row["number"] == "7" and saved:
            figures["storage"] = f"{saved.group(1)}%"
        clone = re.search(r"~?([\d.]+)x faster than", row["result"])
        if row["number"] == "5" and clone:
            figures["clone"] = f"{clone.group(1)}×"
    return figures


def project_version(root: Path = ROOT) -> str:
    """The newest CHANGELOG release; the release gate checks that it matches the tag being published."""
    newest = parse_changelog(read(root / "development" / "CHANGELOG.md"))
    return newest[0]["version"] if newest else "v0.0.0"


def render_release(release: dict, latest: bool) -> str:
    parts = [f'<article class="entry reveal"><div class="when"><b>{html.escape(release["version"])}'
             f'{"<span class=tag>Latest</span>" if latest else ""}</b>{html.escape(release["date"])}<br>{html.escape(release["phase"])}</div><div>']
    if release["summary"]:
        parts.append(f'<p class="summary">{inline(release["summary"])}</p>')
    for name in ("Added", "Changed", "Fixed"):
        bullets = release["sections"].get(name)
        if bullets:
            parts.append(f"<h4>{name}</h4><ul>" + "".join(f"<li>{inline(b)}</li>" for b in bullets) + "</ul>")
    parts.append("</div></article>")
    return "".join(parts)


def render_problem(problem: dict) -> str:
    sev, state = severity_class(problem["severity"]), status_class(problem["status"])
    rows = "".join(f"<dt>{label}</dt><dd>{inline(problem[key])}</dd>" for label, key in
                   (("Problem", "problem"), ("Fix", "fix"), ("Verified", "verification")) if problem[key])
    plain = re.sub(r"[`🟢🟡🔴]", "", problem["status"]).strip()
    return (f'<article class="problem" data-severity="{sev}" data-status="{state}" id="p{problem["number"]}">'
            f'<h3>#{problem["number"]} · {inline(problem["title"])}</h3><div class="meta">'
            f'<span class="sev {sev}">{html.escape(problem["severity"])}</span><span class="sev">{html.escape(plain)}</span></div>'
            f"<dl>{rows}</dl></article>")


def render_bench(rows: list[dict]) -> str:
    body = "".join(f"<tr><td class=mono>{html.escape(r['number'])}</td><td>{inline(r['name'])}</td><td>{inline(r['result'])}</td></tr>" for r in rows)
    return f'<table class="bench"><thead><tr><th>#</th><th>Benchmark</th><th>Versus the best competitor</th></tr></thead><tbody>{body}</tbody></table>'


def page(template: str, **values: str) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", value)
    return out


def build(out: Path, root: Path = ROOT, version: str | None = None) -> list[str]:
    """Writes the site into `out`; returns the relative paths written."""
    templates = root / "website" / "templates"
    version = version or project_version(root)
    releases = parse_changelog(read(root / "development" / "CHANGELOG.md"))
    problems = parse_problems(read(root / "development" / "Probleme.md"))
    rows = parse_benchmarks(read(root / "README.md"))
    figures = headline_numbers(rows)
    layout = read(templates / "layout.html")
    common = {"version": html.escape(version), "repo": REPO_URL, "domain": DOMAIN, "download": DOWNLOAD}

    def wrap(name: str, title: str, body: str) -> str:
        return page(layout, title=html.escape(title), body=body, **common)

    pages = {
        "index.html": wrap("index", "Aether-Vault — version control for ML artifacts", page(
            read(templates / "index.html"), hashing=figures.get("hashing", "—"), storage=figures.get("storage", "—"),
            clone=figures.get("clone", "—"), bench=render_bench(rows), **common)),
        "changelog.html": wrap("changelog", "Changelog — Aether-Vault", page(
            read(templates / "changelog.html"), entries="".join(render_release(r, i == 0) for i, r in enumerate(releases)), **common)),
        "problems.html": wrap("problems", "Problems — Aether-Vault", page(
            read(templates / "problems.html"), entries="".join(render_problem(p) for p in problems),
            total=str(len(problems)), open=str(sum(1 for p in problems if status_class(p["status"]) != "fixed")), **common)),
    }
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, content in pages.items():
        (out / name).write_bytes(content.encode("utf-8"))
        written.append(name)
    assets = out / "assets"
    if assets.exists():
        shutil.rmtree(assets)
    shutil.copytree(root / "website" / "assets", assets)
    written.append("assets/")
    (out / "CNAME").write_bytes(f"{DOMAIN}\n".encode())
    (out / ".nojekyll").write_bytes(b"")
    urls = "".join(f"<url><loc>https://{DOMAIN}/{n if n != 'index.html' else ''}</loc></url>" for n in pages)
    (out / "sitemap.xml").write_bytes(
        f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'.encode())
    (out / "robots.txt").write_bytes(f"User-agent: *\nAllow: /\nSitemap: https://{DOMAIN}/sitemap.xml\n".encode())
    return written + ["CNAME", ".nojekyll", "sitemap.xml", "robots.txt"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="site", help="output directory")
    parser.add_argument("--version", help="version label (default: newest CHANGELOG release)")
    args = parser.parse_args(argv)
    written = build(Path(args.out), version=args.version)
    print(f"wrote {len(written)} items to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
