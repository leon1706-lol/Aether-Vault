"""`from av_sdk import Migration`: the same engine as `av migrate`.

    report = Migration.from_path("./project").run().report()
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from av_integrations.migration import engine, report as reports
from av_integrations.migration import plan as plans
from av_integrations.migration.state import State


class Plan(dict[str, Any]):
    def summary(self) -> str:
        return (f"{self['id']}: {self['source']['platform']} at {self['source']['location']}, {self['revisions']} "
                f"revisions, {self['files']} files, {self['bytes']} bytes")


class Migration:
    def __init__(self, location: str, source: str = "", into: str | Path | None = None, connection: str = "") -> None:
        self.location, self.source, self.connection = str(location), source, connection
        local = Path(self.location).is_dir()
        self.into = Path(into).resolve() if into else (Path(self.location).resolve() if local else Path.cwd())
        self.id = ""

    @classmethod
    def from_path(cls, path: str | Path, into: str | Path | None = None) -> Migration:
        return cls(str(path), into=into)

    @classmethod
    def from_source(cls, source: str, location: str, into: str | Path | None = None, connection: str = "") -> Migration:
        return cls(location, source, into, connection)

    def plan(self, **options: Any) -> Plan:
        """Looks at the source; nothing is written."""
        chosen = plans.options(connection=self.connection, **options)
        return Plan(engine.make_plan(self.location, self.source, chosen))

    def run(self, *, verify: bool | str = True, preserve_history: bool = True, on_secret: str = "",
            plan: dict[str, Any] | None = None, **options: Any) -> Migration:
        """Approves the plan (the one given, or a new one) and runs it to its end."""
        if plan is None:
            level = verify if isinstance(verify, str) else ("full" if verify else "none")
            plan = self.plan(verify=level, mode="history" if preserve_history else "snapshot", **options)
        self.id = engine.prepare(self.into, dict(plan)).id
        engine.run(self.into, self.id, on_secret=on_secret)
        return self

    def _state(self) -> State:
        return State(self.into, self.id)

    def report(self) -> dict[str, Any]:
        return reports.build(self._state())

    def certificate(self) -> dict[str, Any] | None:
        path = self._state().folder / "certificate.json"
        if not path.is_file():
            return None
        import json

        document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return document

    def verify(self, against_source: bool = False) -> dict[str, Any]:
        return engine.verify(self.into, self.id, against_source=against_source)

    def rollback(self) -> dict[str, Any]:
        return engine.rollback(self.into, self.id)
