"""Decide which CI jobs a change can affect: `code=false` only for a pure text change.

Usage: python scripts/ci_scope.py EVENT [--base REF]    prints `code=true|false` for $GITHUB_OUTPUT
Anything unknown, a changed workflow, a push, a tag or a manual run means everything.
"""
import argparse
import subprocess
import sys

# Folders that hold only text no code reads at run time. Markdown elsewhere counts too, except inside what gets built.
TEXT_FOLDERS = ("docs/", "website/", ".github/ISSUE_TEMPLATE/")
BUILT = ("python/", "packaging/", "src/", "webui/", "desktop/", "tests/")


def is_text(path: str) -> bool:
    if path.startswith(TEXT_FOLDERS):
        return True
    return path.endswith(".md") and not path.startswith(BUILT)


def needs_code_jobs(event: str, changed) -> bool:
    return event != "pull_request" or not changed or not all(is_text(path) for path in changed)


def changed_since(base: str) -> list[str]:
    out = subprocess.run(["git", "diff", "--name-only", "--no-renames", f"{base}...HEAD"], check=True, capture_output=True, text=True, encoding="utf-8")
    return [line for line in out.stdout.splitlines() if line]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event")
    parser.add_argument("--base", default="")
    args = parser.parse_args(argv)
    changed = changed_since(args.base) if args.event == "pull_request" and args.base else []
    print(f"code={'true' if needs_code_jobs(args.event, changed) else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
