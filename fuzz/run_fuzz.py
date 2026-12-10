"""Runs one fuzz target under Atheris (Linux + clang, CI): `python fuzz/run_fuzz.py TARGET [-- atheris args]`.

Without Atheris installed it falls back to replaying the corpus, so the script is usable
anywhere. `python fuzz/run_fuzz.py --list` prints the targets."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import targets  # noqa: E402

CORPUS = Path(__file__).resolve().parent / "corpus"


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "--list":
        print("\n".join(sorted(targets.TARGETS)))
        return 0
    name, rest = argv[0], argv[1:]
    if name not in targets.TARGETS:
        print(f"unknown target {name!r}; see --list", file=sys.stderr)
        return 2
    fn = targets.TARGETS[name]
    try:
        import atheris
    except ImportError:
        for seed in sorted((CORPUS / name).glob("*")):
            fn(seed.read_bytes())
        print(f"atheris not installed: replayed the {name} corpus")
        return 0
    sys.argv = [sys.argv[0], str(CORPUS / name), *rest]
    atheris.instrument_all()
    atheris.Setup(sys.argv, fn)
    atheris.Fuzz()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
