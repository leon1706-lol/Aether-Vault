#!/usr/bin/env python3
"""Fails when a GPL or AGPL package is among what Aether-Vault ships: the Python dependencies (with the shipped
extras), the web UI's production packages and, with --cargo, the desktop app's crates. LGPL is allowed. Also fails when a
source file of this repository declares the GPL outside the one folder that may."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: Extras we install or document as part of the product; framework plugins bring the user's own stack.
SHIPPED_EXTRAS = ("ask", "s3", "azure", "sign", "watch")
_COPYLEFT = re.compile(r"(?<![A-Za-z])A?GPL|GNU (Affero )?General Public", re.IGNORECASE)


def is_copyleft(expression: str) -> bool:
    """An SPDX-like expression is a problem only when every alternative of an OR needs GPL or AGPL."""
    return all(_COPYLEFT.search(part) for part in re.split(r"\s+OR\s+|/", expression.strip("() "))) if expression else False


def python_license(dist) -> str:
    meta = dist.metadata
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classifiers = [c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return " OR ".join(classifiers)  # several classifiers mean a choice
    # Free text: only a short name says what it is; a pasted license text mentions others.
    text = (meta.get("License") or "").strip()
    return text if len(text) <= 100 and "\n" not in text else ""


def _name(requirement: str) -> str:
    return re.match(r"[A-Za-z0-9._-]+", requirement).group(0).lower().replace("_", "-")


def python_problems(project: str = "aether-vault", find=importlib.metadata.distribution) -> list[str]:
    queue, seen, problems = [(project, SHIPPED_EXTRAS)], set(), []
    while queue:
        name, extras = queue.pop()
        if (name, extras) in seen:
            continue
        seen.add((name, extras))
        try:
            dist = find(name)
        except importlib.metadata.PackageNotFoundError:
            continue  # not installed here: a platform-only dependency
        license_text = python_license(dist)
        if name != project and is_copyleft(license_text):
            problems.append(f"python: {name} ({license_text})")
        for requirement in dist.requires or []:
            spec, _, marker = requirement.partition(";")
            wanted = re.search(r"extra\s*==\s*['\"]([^'\"]+)", marker)
            if wanted and wanted.group(1) not in extras:
                continue
            asked = re.search(r"\[([^\]]+)\]", spec)
            queue.append((_name(spec), tuple(e.strip() for e in asked.group(1).split(",")) if asked else ()))
    return sorted(set(problems))


def npm_problems(lockfile: Path) -> list[str]:
    packages = json.loads(lockfile.read_text(encoding="utf-8")).get("packages", {})
    return sorted(f"npm: {path.rsplit('node_modules/', 1)[-1]} ({entry['license']})"
                  for path, entry in packages.items()
                  if path and not entry.get("dev") and is_copyleft(str(entry.get("license", ""))))


def cargo_problems(manifest: Path, run=subprocess.run) -> list[str]:
    done = run(["cargo", "metadata", "--format-version", "1", "--locked", "--manifest-path", str(manifest)],
               capture_output=True, encoding="utf-8", check=True)
    return sorted(f"cargo: {p['name']} ({p['license']})" for p in json.loads(done.stdout)["packages"]
                  if is_copyleft(p.get("license") or ""))


#: The one exception: the optional Linux kernel module, its own source package under the kernel's licence.
GPL_FOLDER = "packaging/aether-vault-kmod/"
# REUSE-IgnoreStart
_DECLARED = re.compile(r"^\W{0,6}SPDX-License-Identifier:[ \t]*(.+?)[ \t]*(?:\*/|-->)?\r?$", re.MULTILINE)
# REUSE-IgnoreEnd


def tracked_files(root: Path = ROOT) -> list[str]:
    done = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=False)
    return [name for name in done.stdout.decode("utf-8", "replace").split("\0") if name]


def source_problems(root: Path = ROOT, files: list[str] | None = None) -> list[str]:
    problems = []
    for name in tracked_files(root) if files is None else files:
        if name.startswith((GPL_FOLDER, "LICENSES/")):
            continue
        try:
            with open(root / name, "rb") as handle:
                head = handle.read(2048).decode("utf-8", "replace")
        except OSError:
            continue
        found = _DECLARED.search(head)
        if found and is_copyleft(found.group(1)):
            problems.append(f"source: {name} declares {found.group(1)} outside {GPL_FOLDER}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cargo", action="store_true", help="also check the desktop app's crates (needs cargo)")
    args = parser.parse_args(argv)
    problems = python_problems() + npm_problems(ROOT / "webui" / "package-lock.json") + source_problems()
    if args.cargo:
        if shutil.which("cargo") is None:
            problems.append("cargo: not installed, so the crates could not be checked")
        else:
            problems += cargo_problems(ROOT / "desktop" / "src-tauri" / "Cargo.toml")
    for problem in problems:
        print(problem, file=sys.stderr)
    print("licenses: no GPL or AGPL package in what is shipped" if not problems
          else f"licenses: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
