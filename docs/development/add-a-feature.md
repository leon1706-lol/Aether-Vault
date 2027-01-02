# Add a feature

Every feature of AV lives in one folder under `python/av_areas/`. This page builds a small one from start to end: `av
coffee`, which says how much coffee and water you need. The test suite runs every block on this page, so what you read
here works.

The rules it follows are in [the architecture](https://github.com/leon1706-lol/Aether-Vault/blob/master/development/architecture.md).

## 1. Start the area

```sh
python scripts/new_area.py coffee --lite
python scripts/build_registry.py
```

You now have a command (`av coffee show`), an SDK method, a server route, a README and a test. `--lite` means AV Lite
carries the area; leave it out for a feature of AV Main.

The first test fails on purpose, until the area does its job:

<!-- this command fails -->
```sh
python -m pytest tests/areas/coffee -q
```

## 2. Make it answer

A service takes a request, does the work and returns a result. It prints nothing. A refusal is an `AVError` with one of
the published codes.

```python
# python/av_areas/coffee/service.py
"""What the coffee area does. Prints nothing; a refusal is an `AVError`."""
from __future__ import annotations

from . import contracts


def show(request: contracts.Show, context) -> dict:
    return {"grams_per_cup": 12, "ml_per_cup": 250}
```

## 3. Add a second operation

```sh
python scripts/new_operation.py coffee ratio
python scripts/build_registry.py
```

It added the request to `contracts.py`, the declaration to `area.py`, a function to `service.py` and a test. Give the
request its field:

```python
# python/av_areas/coffee/contracts.py
"""What each coffee operation takes."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Show:
    pass


@dataclass(frozen=True)
class Ratio:
    cups: int = 1
```

and the function its work:

```python
# python/av_areas/coffee/service.py
"""What the coffee area does. Prints nothing; a refusal is an `AVError`."""
from __future__ import annotations

from av_core.errors import AVError

from . import contracts


def show(request: contracts.Show, context) -> dict:
    return {"grams_per_cup": 12, "ml_per_cup": 250}


def ratio(request: contracts.Ratio, context) -> dict:
    if request.cups < 1:
        raise AVError("validation", "brew at least one cup")
    return {"grams": 12 * request.cups, "ml": 250 * request.cups}
```

An operation that only reads needs nothing more in `area.py`. One that changes something also says what it changes
(`effects=`) and which lifecycle kinds it writes, or why it writes none (`no_kinds_reason=`).

## 4. Show it on the surfaces

The command, the SDK method and a server route all run the same operation, so none of them can skip a check.

```python
# python/av_areas/coffee/command.py
"""av coffee."""
import click

from av_cli import frame, output

from . import area, contracts


@click.group(name="coffee")
def coffee_group() -> None:
    """Coffee and water for a pot."""


@coffee_group.command("show")
def show_command() -> None:
    """What one cup takes."""
    found = frame.run(area.SHOW, contracts.Show())
    if output.finish("coffee show", found):
        return
    click.echo(f"{found['grams_per_cup']} g to {found['ml_per_cup']} ml")


@coffee_group.command("ratio")
@click.argument("cups", type=int)
def ratio_command(cups: int) -> None:
    """Coffee and water for CUPS cups."""
    found = frame.run(area.RATIO, contracts.Ratio(cups))
    if output.finish("coffee ratio", found):
        return
    click.echo(f"{found['grams']} g to {found['ml']} ml")
```

```python
# python/av_areas/coffee/sdk.py
"""The coffee area's methods of `av_sdk.Repo`."""
from __future__ import annotations

from . import area, contracts


class Methods:
    def coffee_show(self) -> dict:
        return self._operate(area.SHOW, contracts.Show())

    def coffee_ratio(self, cups: int = 1) -> dict:
        return self._operate(area.RATIO, contracts.Ratio(cups))
```

## 5. Test it

Test the service without any surface, and each surface once.

```python
# tests/areas/coffee/test_area_coffee_ratio.py
"""coffee.ratio."""
import pytest

from av_areas.coffee import area, contracts
from av_core import operations
from av_core.errors import AVError


def test_three_cups():
    assert operations.run(area.RATIO, contracts.Ratio(3), operations.Context()) == {"grams": 36, "ml": 750}


def test_no_cup_is_refused():
    with pytest.raises(AVError) as refused:
        operations.run(area.RATIO, contracts.Ratio(0), operations.Context())
    assert refused.value.code == "validation"
```

```python
# tests/areas/coffee/test_area_coffee_first.py
"""The coffee area on the command line."""
from click.testing import CliRunner

from av_cli.main import cli


def test_a_cup():
    assert "12 g to 250 ml" in CliRunner().invoke(cli, ["coffee", "show"]).output
```

```sh
python -m pytest tests/areas/coffee tests/test_structure.py -q
av coffee ratio 3
```

## 6. Before you commit

On the real project, also run:

- `python scripts/build_cli_manifest.py`, `python scripts/build_docs.py` and `python scripts/docs_facts.py --write`,
  so the command reference and the counts include your command;
- `python scripts/formal_inventory.py --draft`, then give each new function a status;
- `ruff check .`, `python scripts/typecheck.py` and `python scripts/duplication_check.py`;
- the whole test suite, with a CHANGELOG entry and the area's README.

A change to the database needs a table in `server/tables.py`, an Alembic revision and a tenant rule; the architecture
says how.
