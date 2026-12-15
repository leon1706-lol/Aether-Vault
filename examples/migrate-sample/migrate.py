"""Moves a Git LFS and/or DVC working tree under Aether-Vault.

    python migrate.py DIR [--message "import from git-lfs/dvc"]

It does not touch Git history: it checks that every large file is really on disk (not an LFS pointer, not a missing DVC
output), writes an `.avignore` that leaves `.git`, `.dvc` and the DVC cache out, then runs `av init`, `av add .` and
`av commit`. Exit status 2 means "fix what it printed, then run it again".
"""
import argparse
import subprocess
import sys
from pathlib import Path

POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"
IGNORE = ".git/\n.dvc/\n.dvcignore\n"


def problems(root: Path) -> list[str]:
    found = []
    for path in root.rglob("*"):
        if ".git" in path.parts or ".dvc" in path.parts or not path.is_file() or path.stat().st_size > 1024:
            continue
        with open(path, "rb") as f:
            if f.read(len(POINTER_PREFIX)) == POINTER_PREFIX:
                found.append(f"{path.relative_to(root)} is a Git LFS pointer; run `git lfs pull` first")
    for stub in root.rglob("*.dvc"):
        if ".git" in stub.parts or ".dvc" in stub.parts:
            continue
        target = stub.with_suffix("")
        if not target.exists():
            found.append(f"{target.relative_to(root)} (tracked by {stub.name}) is missing; run `dvc pull` first")
    return found


def migrate(root: Path, message: str, av: str = "av") -> int:
    issues = problems(root)
    if issues:
        print("\n".join(issues), file=sys.stderr)
        return 2
    ignore = root / ".avignore"
    if not ignore.exists():
        ignore.write_text(IGNORE, encoding="utf-8", newline="\n")
    for args in (["init", "--mode", "local", "--yes", "--no-repl"], ["add", "."], ["commit", "-m", message, "--no-upload"]):
        result = subprocess.run([av, *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode != 0:
            print(result.stdout + result.stderr, file=sys.stderr)
            return result.returncode
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dir")
    ap.add_argument("--message", default="import from git-lfs/dvc")
    a = ap.parse_args()
    sys.exit(migrate(Path(a.dir), a.message))
