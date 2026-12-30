"""Has a tool this project reads from moved on? Compares the releases on PyPI with what the lock files test, and the
public answers the adapters read with `development/integration-shapes.json`. Exit code 1 when something differs.

    python scripts/integrations_drift.py [--out report.md]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SHAPES = ROOT / "development" / "integration-shapes.json"
LOCKS = ROOT / "requirements" / "ci"
TOOLS = ("deltalake", "dvc", "huggingface-hub", "mlflow", "oxenai", "pyarrow", "pyiceberg", "tensorboard", "trackio")
Fetch = Callable[[str], Any]


def fetch(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "integrations-drift", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310 -- fixed https addresses
        return json.loads(answer.read(20_000_000))


def release(version: str) -> tuple[int, int]:
    found = re.match(r"(\d+)(?:\.(\d+))?", version)
    return (int(found[1]), int(found[2] or 0)) if found else (0, 0)


def tested(locks: Path = LOCKS) -> dict[str, str]:
    """The newest version of each tool that a CI lock file pins."""
    found: dict[str, str] = {}
    for path in sorted(locks.glob("*.txt")):
        for name, version in re.findall(r"^([A-Za-z0-9_.-]+)==([0-9][0-9.]*)", path.read_text(encoding="utf-8"), re.M):
            if name in TOOLS and release(version) >= release(found.get(name, "0")):
                found[name] = version
    return found


def present(document: Any, key: str) -> bool:
    for part in key.split("."):
        if isinstance(document, list):
            if not part.isdigit() or int(part) >= len(document):
                return False
            document = document[int(part)]
        elif isinstance(document, dict) and part in document:
            document = document[part]
        else:
            return False
    return True


def releases(pinned: dict[str, str], get: Fetch) -> list[str]:
    found = []
    for name, version in sorted(pinned.items()):
        try:
            latest = str(get(f"https://pypi.org/pypi/{name}/json")["info"]["version"])
        except (OSError, ValueError, KeyError) as error:
            found.append(f"{name}: could not ask PyPI ({type(error).__name__})")
            continue
        if release(latest) > release(version):
            found.append(f"{name}: {latest} is out, the tests use {version}")
    return found


def shapes(interfaces: list[dict[str, Any]], get: Fetch) -> list[str]:
    found = []
    for interface in interfaces:
        try:
            document = get(interface["url"])
        except (OSError, ValueError) as error:
            found.append(f"{interface['name']}: no answer ({type(error).__name__})")
            continue
        missing = [key for key in interface["keys"] if not present(document, key)]
        if missing:
            found.append(f"{interface['name']}: no longer there: {', '.join(missing)}")
    return found


def main(argv: list[str] | None = None, get: Fetch = fetch) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    found = releases(tested(), get) + shapes(json.loads(SHAPES.read_text(encoding="utf-8"))["interfaces"], get)
    text = "\n".join(f"- {line}" for line in found) or "Nothing differs."
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
