#!/usr/bin/env python3
"""Add one operation to an area: `python scripts/new_operation.py AREA VERB`.

Writes the request, the service function, the declaration in `area.py` and a first test that fails until the operation
does its job. The command, SDK method and route that run it are added by hand (docs/development/add-a-feature.md)."""
from __future__ import annotations

import argparse
import keyword
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _add(path: Path, text: str) -> None:
    raw = path.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    path.write_bytes((raw.rstrip("\r\n") + nl + nl + nl + text.replace("\n", nl)).encode("utf-8"))


def _declare(path: Path, constant: str, declaration: str) -> None:
    """Puts the declaration before `AREA = Area(` and into its operations, however the area lists them."""
    raw = path.read_bytes().decode("utf-8")
    nl = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    if "\nAREA = Area(" not in text:
        raise ValueError(f"{path} has no `AREA = Area(`")
    text = text.replace("\nAREA = Area(", f"\n{declaration}\n\nAREA = Area(", 1)
    listed = re.search(r"\n    operations=\(([^()]*)\),\n", text)
    if listed:  # a literal tuple; the generated forms (`tuple(... globals() ...)`) need nothing
        names = [n.strip() for n in listed.group(1).split(",") if n.strip()] + [constant]
        text = text[:listed.start()] + f"\n    operations=({', '.join(names)}),\n" + text[listed.end():]
    path.write_bytes(text.replace("\n", nl).encode("utf-8"))


def create(root: Path, area: str, verb: str) -> list[Path]:
    folder = root / "python" / "av_areas" / area
    if not (folder / "area.py").is_file():
        raise ValueError(f"there is no area {area!r}; start it with scripts/new_area.py")
    if not verb.isidentifier() or keyword.iskeyword(verb) or verb != verb.lower():
        raise ValueError(f"{verb!r} is not a lower-case Python name")
    constant, request = verb.upper(), "".join(part.title() for part in verb.split("_"))
    declared = (folder / "area.py").read_text(encoding="utf-8")
    if f'"{area}.{verb}"' in declared or re.search(rf"^{constant} = ", declared, re.M):
        raise ValueError(f"{area} has an operation or a name {verb} already")
    body = f"def {verb}(request: contracts.{request}, context) -> dict:\n    return {{}}\n"
    if (folder / "service.py").is_file():
        service, run = folder / "service.py", f"service:{verb}"
        _add(service, body)
    else:
        service, run = folder / "service" / f"{verb}.py", f"service.{verb}:{verb}"
        if service.exists():
            raise ValueError(f"{service} is there already")
        service.parent.mkdir(exist_ok=True)
        service.write_bytes((f'"""{area}.{verb}."""\nfrom __future__ import annotations\n\nfrom .. import contracts\n\n\n'
                             + body).encode("utf-8"))
    _add(folder / "contracts.py", f"@dataclass(frozen=True)\nclass {request}:\n    pass\n")
    _declare(folder / "area.py", constant,
             f'{constant} = Operation(id="{area}.{verb}", run="{run}", takes=contracts.{request}, gives=dict)')
    test = root / "tests" / "areas" / area / f"test_area_{area}_{verb}.py"
    test.parent.mkdir(parents=True, exist_ok=True)
    module = run.partition(":")[0]
    imported = f"from av_areas.{area} import service" if module == "service" else f"from av_areas.{area}.service import {verb}"
    test.write_bytes((f'"""{area}.{verb}. The first test fails until the operation does its job."""\nimport pytest\n\n'
                      f'{imported}  # noqa: F401\n\n\ndef test_{verb}_does_its_job():\n'
                      f'    pytest.fail("say here what {area}.{verb} must answer, then make it answer that")\n').encode("utf-8"))
    return [folder / "area.py", folder / "contracts.py", service, test]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("area")
    parser.add_argument("verb")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        made = create(args.root, args.area, args.verb)
    except ValueError as exc:
        print(f"new_operation: {exc}")
        return 1
    print("\n".join(str(path.relative_to(args.root)) for path in made))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
