"""Every relative link and anchor in every tracked Markdown file resolves, and AV:*_START/END markers pair up."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_FENCE = re.compile(r"^(```|~~~).*?^\1", re.M | re.S)
_SKIP = ("http://", "https://", "mailto:", "#!", "tel:")
_VAULT = "Aether-vault-Obsidian-Vault"  # git-ignored, local-only


def _tracked_markdown() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "*.md"], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout.split("\n")
    return sorted(ROOT / p for p in set(out + untracked) if p and not p.startswith("Aether-vault-Obsidian-Vault/")
                  and (ROOT / p).is_file() and not p.startswith(("site/", "venv/")))


def _slug(heading: str) -> str:
    text = re.sub(r"<[^>]+>|`", "", heading).strip().lower()
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return re.sub(r"\s", "-", text)


def _anchors(path: Path) -> set[str]:
    body = _FENCE.sub("", path.read_text(encoding="utf-8"))
    seen: dict[str, int] = {}
    out = set()
    for match in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", body, re.M):
        slug = _slug(match.group(1))
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        out.add(slug if n == 0 else f"{slug}-{n}")
    out |= set(re.findall(r'<a (?:name|id)="([^"]+)"', body))
    return out


def test_relative_links_and_anchors_resolve():
    problems = []
    for path in _tracked_markdown():
        text = _FENCE.sub("", path.read_text(encoding="utf-8"))
        for target in _LINK.findall(text):
            if target.startswith(_SKIP):
                continue
            file_part, _, anchor = target.partition("#")
            dest = path if not file_part else (path.parent / file_part.split("?")[0]).resolve()
            if _VAULT in dest.parts:
                continue
            if file_part and not dest.exists():
                problems.append(f"{path.relative_to(ROOT)}: {target} (no such file)")
            elif anchor and dest.suffix == ".md" and anchor not in _anchors(dest):
                problems.append(f"{path.relative_to(ROOT)}: {target} (no such heading)")
    assert problems == []


def test_marker_pairs_are_balanced():
    problems = []
    for path in _tracked_markdown():
        text = path.read_text(encoding="utf-8")
        starts = re.findall(r"AV:([A-Z_]+)_START", text)
        ends = re.findall(r"AV:([A-Z_]+)_END", text)
        if sorted(starts) != sorted(ends):
            problems.append(f"{path.relative_to(ROOT)}: {starts} vs {ends}")
    assert problems == []
