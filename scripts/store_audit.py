"""The exact packages of every listed plugin's newest version, as pins for a vulnerability check.

    python scripts/store_audit.py --out pins.txt     # exit 0; the file is empty when nothing is listed

The weekly job in `.github/workflows/integrations-drift.yml` runs `pip-audit` over the file."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pins(store: Path) -> list[str]:
    found: set[str] = set()
    for path in sorted((store / "plugins").glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("status") == "blocked" or not entry.get("versions"):
            continue
        for item in entry["versions"][-1].get("files", []):
            name, version = str(item["name"]).split("-")[:2]
            if name.lower() != "aether_vault_plugin_sdk":  # AV's own, checked with AV
                found.add(f"{name}=={version}")
    return sorted(found)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--store", type=Path, default=ROOT / "store")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    args.out.write_text("".join(f"{line}\n" for line in pins(args.store)), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
