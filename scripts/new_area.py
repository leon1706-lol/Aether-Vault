#!/usr/bin/env python3
"""Start a new area: `python scripts/new_area.py NAME [--lite]`.

Writes `python/av_areas/NAME/` with one read operation on the command line, in the SDK and as a server route, and a
first test that fails until the area does its job. `--lite` makes an area AV Lite carries; without it the area needs
AV Main and ships only in the `aether-vault` wheel. Then `python scripts/build_registry.py` makes `av NAME` exist."""
from __future__ import annotations

import argparse
import keyword
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FILES = {
    "__init__.py": '"""The NAME area."""\n',
    "area.py": '''"""What the NAME area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

SHOW = Operation(id="NAME.show", run="service:show", takes=contracts.Show, gives=dict)

AREA = Area(
    name="NAME",
    edition="EDITION",
    ships="EDITION",
    sdk="sdk:Methods",
    routes="server.routes:router",
    tenant_prefixes=("/api/NAME",),
    commands=(Command("COMMAND", "NAME_group"),),
    operations=tuple(value for value in list(globals().values()) if isinstance(value, Operation)),
)
''',
    "contracts.py": '''"""What each NAME operation takes."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Show:
    pass
''',
    "service.py": '''"""What the NAME area does. Prints nothing; a refusal is an `AVError`."""
from __future__ import annotations

from . import contracts


def show(request: contracts.Show, context) -> dict:
    return {"area": "NAME"}
''',
    "command.py": '''"""av COMMAND."""
import click

from av_cli import frame, output

from . import area, contracts


@click.group(name="COMMAND")
def NAME_group() -> None:
    """The NAME area."""


@NAME_group.command("show")
def show_command() -> None:
    """Show what the area answers."""
    found = frame.run(area.SHOW, contracts.Show())
    if output.finish("COMMAND show", found):
        return
    click.echo(found["area"])
''',
    "sdk.py": '''"""The NAME area's methods of `av_sdk.Repo`."""
from __future__ import annotations

from . import area, contracts


class Methods:
    def NAME_show(self) -> dict:
        return self._operate(area.SHOW, contracts.Show())
''',
    "server/__init__.py": '"""The NAME area\'s side of the registry server."""\n',
    "server/routes.py": '''"""HTTP routes of the NAME area."""
from fastapi import APIRouter

from av_core import operations

from .. import area, contracts

router = APIRouter()


@router.get("/api/NAME")
def show() -> dict:
    return operations.run(area.SHOW, contracts.Show(), operations.Context(caller="server"))
''',
    "README.md": '''# NAME

What this area is for, in one or two sentences.

    av COMMAND show

Needs: nothing beyond the repository.
''',
}

FIRST_TEST = '''"""The NAME area. The first test fails until the area does its job."""
import pytest

from av_areas.NAME import area, command, contracts, sdk, service  # noqa: F401
from av_areas.NAME.server import routes  # noqa: F401


def test_NAME_does_its_job():
    pytest.fail("say here what `av COMMAND show` must answer, then make service.show answer it")
'''


def create(root: Path, name: str, edition: str = "main") -> list[Path]:
    """The files of a new area; refuses a name that is no identifier or an area that exists."""
    folder = root / "python" / "av_areas" / name
    if not name.isidentifier() or keyword.iskeyword(name) or name != name.lower():
        raise ValueError(f"{name!r} is not a lower-case Python name")
    if folder.exists():
        raise ValueError(f"the area {name} is there already: {folder}")
    wanted = {folder / path: text for path, text in FILES.items()}
    wanted[root / "tests" / "areas" / name / f"test_area_{name}_first.py"] = FIRST_TEST
    for path, text in wanted.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.replace("NAME", name).replace("COMMAND", name.replace("_", "-"))
                         .replace("EDITION", edition).encode("utf-8"))
    return sorted(wanted)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--lite", action="store_true", help="AV Lite carries it too")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        made = create(args.root, args.name, "lite" if args.lite else "main")
    except ValueError as exc:
        print(f"new_area: {exc}")
        return 1
    print("\n".join(str(path.relative_to(args.root)) for path in made))
    print("\nnext: python scripts/build_registry.py, then make the first test pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
