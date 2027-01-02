"""How an area declares itself. Each `av_areas/<name>/area.py` holds one `AREA = Area(...)`: data only, no logic.

`scripts/build_registry.py` reads these declarations and writes every list that used to be kept by hand.
"""
from __future__ import annotations

from dataclasses import dataclass

EDITIONS = ("lite", "main")
EFFECTS = ("reads", "network", "writes_vault", "writes_files", "writes_registry", "runs_code", "publishes", "deletes")
COSTS = ("none", "download", "compute", "money")


@dataclass(frozen=True)
class Operation:
    """One thing an area can do. Command, SDK, HTTP route, workflow block and MCP tool all run it through
    `av_core.operations.run`."""

    id: str                          # "<area>.<verb>"
    run: str                         # "<module of the area>:<function>", e.g. "service:adopt"
    takes: type                      # the request dataclass
    gives: type                      # the result type
    scope: str = ""                  # right needed, empty for a local read
    effects: tuple[str, ...] = ("reads",)
    repeatable: bool = True          # running it twice with the same request does no harm
    cost: str = "none"
    kinds: tuple[str, ...] = ()      # lifecycle kinds it writes
    no_kinds_reason: str = ""        # why a changing operation writes none
    feature: str = ""                # plan feature it needs
    named: bool = False              # a signed-in caller that holds the scope by name, never the "*" of an unprotected registry

    @property
    def area(self) -> str:
        return self.id.partition(".")[0]

    @property
    def changes_something(self) -> bool:
        return any(effect not in ("reads", "network") for effect in self.effects)


@dataclass(frozen=True)
class Command:
    """A top-level `av` command of the area: `name` is what the user types, `attr` the click object in `module`."""

    name: str
    attr: str
    edition: str = ""                # empty: the area's edition
    module: str = "command"          # inside the area, such as "command.run"
    main_only: tuple[str, ...] = ()  # subcommands of a Lite command that need AV Main, such as "workload bind"
    main_options: tuple[str, ...] = ()   # options of a Lite command that need AV Main, as the docs name them


@dataclass(frozen=True)
class Edge:
    source: str                      # lifecycle kind
    type: str
    target: str


@dataclass(frozen=True)
class Screen:
    path: str
    group: str
    label: str
    edition: str = ""
    app_only: bool = False


@dataclass(frozen=True)
class Area:
    name: str
    edition: str
    needs: tuple[str, ...] = ()      # areas whose service.py it may call
    commands: tuple[Command, ...] = ()
    operations: tuple[Operation, ...] = ()
    kinds: tuple[str, ...] = ()
    edges: tuple[Edge, ...] = ()
    events: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    error_codes: tuple[str, ...] = ()
    alert_kinds: tuple[str, ...] = ()
    plan_features: tuple[str, ...] = ()
    screens: tuple[Screen, ...] = ()
    docs: tuple[str, ...] = ()
    routes: str = ""                 # "server.routes:router" when the area has HTTP routes
    sdk: str = ""                    # "sdk:Methods" when the area adds methods to av_sdk.Repo
    tenant_prefixes: tuple[str, ...] = ()   # its routes' URL prefixes, all scoped to the caller's workspace
    ships: str = "lite"              # the wheel that carries the area: "main" for a folder AV Lite does not install
    main_parts: tuple[str, ...] = () # folders of a Lite area that only the AV Main wheel carries, such as "fleet"


def _wheel_problems(area: Area) -> list[str]:
    """A folder AV Lite does not install must not hold anything AV Lite has to run."""
    if area.ships not in EDITIONS:
        return [f"{area.name}: ships in unknown wheel {area.ships!r}"]
    found = []
    if area.ships == "main" and area.edition != "main":
        found.append(f"{area.name}: an area only AV Main installs must be a Main area")
    for command in area.commands:
        edition = command.edition or area.edition
        absent = area.ships == "main" or command.module.split(".")[0] in area.main_parts
        if absent and edition != "main":
            found.append(f"{area.name}: command {command.name} is Lite, but AV Lite does not install its module")
        if (command.main_only or command.main_options) and edition != "lite":
            found.append(f"{area.name}: command {command.name} is Main already, so it marks no Main parts")
    return found


def problems(area: Area, known_scopes: frozenset[str] = frozenset()) -> list[str]:
    """What is wrong with a declaration; the registry is not built while this finds anything."""
    found = []
    if not area.name.isidentifier():
        found.append(f"{area.name}: the name must be a Python identifier")
    for edition in [area.edition, *(c.edition or area.edition for c in area.commands), *(s.edition or area.edition for s in area.screens)]:
        if edition not in EDITIONS:
            found.append(f"{area.name}: unknown edition {edition!r}")
    found += _wheel_problems(area)
    seen: set[str] = set()
    for operation in area.operations:
        where = f"{area.name}: operation {operation.id}"
        if operation.area != area.name or operation.id.count(".") < 1:
            found.append(f"{where} must be named {area.name}.<verb>")
        if operation.id in seen:
            found.append(f"{where} is declared twice")
        seen.add(operation.id)
        if ":" not in operation.run:
            found.append(f"{where}: run must be 'module:function'")
        if set(operation.effects) - set(EFFECTS) or operation.cost not in COSTS:
            found.append(f"{where}: unknown effect or cost")
        if operation.scope and operation.scope not in area.scopes and operation.scope not in known_scopes:
            found.append(f"{where}: scope {operation.scope} is not declared by the area")
        if operation.named and not operation.scope:
            found.append(f"{where}: a named caller needs a scope to hold")
        if set(operation.kinds) - set(area.kinds):
            found.append(f"{where}: writes a kind the area does not declare")
        if operation.changes_something and not operation.kinds and not operation.no_kinds_reason:
            found.append(f"{where} changes something: name its lifecycle kinds or say why it has none")
    return found
