"""What is kept of one migration in `.av/migrations/mig_<8 hex>/`: the plan, a small database and the report. It never
holds a secret, only a connection's name."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from av_engine import fsutil
from av_engine.exceptions import ReportedValidationError

ID = re.compile(r"mig_[0-9a-f]{8}")
#: planned → running → (paused | incomplete) → verified → finalised; or cancelled / rolled back
STATES = ("planned", "running", "paused", "incomplete", "finalised", "cancelled", "rolled_back")


#: what is written down before it runs; `tests/migration/test_kill.py` kills a run in each
STEPS = ("transfer", "finalise", "rollback")


class MigrationError(ReportedValidationError):
    reason = "migration"


def base(repo_root: Path) -> Path:
    return repo_root / ".av" / "migrations"


class State:
    def __init__(self, repo_root: Path, migration_id: str, *, create: bool = False) -> None:
        if not ID.fullmatch(migration_id):
            raise MigrationError(f"'{migration_id}' is not a migration id")
        self.repo_root, self.id = repo_root, migration_id
        self.folder = base(repo_root) / migration_id
        if create:
            self.folder.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(base(repo_root), 0o700)
        elif not (self.folder / "plan.json").is_file():
            raise MigrationError(f"no migration {migration_id} here; `av migrate history` lists them")

    _held: sqlite3.Connection | None = None

    @contextlib.contextmanager
    def session(self) -> Iterator[None]:
        """One open database for many writes; opening it for each is most of the time of a large run."""
        with self.db():
            pass
        connection = self._open()
        self._held = connection
        try:
            yield
        finally:
            self._held = None
            connection.close()

    def _open(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.folder / "state.db", timeout=30)
        connection.execute("PRAGMA synchronous=NORMAL")  # safe with WAL: a power cut loses work, not the database
        return connection

    @contextlib.contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        if self._held is not None:
            with self._held:
                yield self._held
            return
        connection = self._open()
        try:
            connection.executescript(
                "PRAGMA journal_mode=WAL;"
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS revisions (source_id TEXT PRIMARY KEY, commit_hash TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS items (revision TEXT, path TEXT, state TEXT NOT NULL, transferred INTEGER,"
                " verified INTEGER, converted INTEGER, reason TEXT, sha256 TEXT, size INTEGER, PRIMARY KEY (revision, path));"
                "CREATE TABLE IF NOT EXISTS journal (step TEXT, subject TEXT, began REAL, ended REAL,"
                " PRIMARY KEY (step, subject));")
            with connection:
                yield connection
        finally:
            connection.close()

    def get(self, key: str, default: Any = None) -> Any:
        with self.db() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key: str, value: Any) -> None:
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))

    def total(self, prefix: str) -> int:
        """The sum of the numbers stored under keys that start with `prefix`."""
        with self.db() as db:
            row = db.execute("SELECT SUM(CAST(value AS INTEGER)) FROM meta WHERE key >= ? AND key < ?",
                             (prefix, prefix + "\uffff")).fetchone()
        return row[0] or 0

    @property
    def status(self) -> str:
        return str(self.get("status", "planned"))

    def set_status(self, status: str) -> None:
        if status not in STATES:
            raise ValueError(status)
        self.put("status", status)
        self.log("state " + status, step="state")

    def plan(self) -> dict[str, Any]:
        plan: dict[str, Any] = json.loads(fsutil.read_text_with_retry(self.folder / "plan.json"))
        return plan

    def write_json(self, name: str, value: Any) -> None:
        fsutil.atomic_write_text(self.folder / name, json.dumps(value, indent=1, sort_keys=True) + "\n")

    def log(self, message: str, **fields: Any) -> None:
        record = {"at": round(time.time(), 3), "migration": self.id, **fields, "message": message}
        with open(self.folder / "log.ndjson", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")

    def record(self, revision: str, path: str, state: str, *, transferred: bool = False, verified: bool = False,
               converted: bool = False, reason: str = "", sha256: str = "", size: int = 0) -> None:
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?)",
                       (revision, path, state, transferred, verified, converted, reason, sha256, size))

    def items(self, revision: str | None = None) -> list[dict[str, Any]]:
        where, values = (" WHERE revision=?", (revision,)) if revision is not None else ("", ())
        with self.db() as db:
            cursor = db.cursor()
            cursor.row_factory = sqlite3.Row
            return [dict(row) for row in cursor.execute(f"SELECT * FROM items{where} ORDER BY revision, path", values)]

    def begin(self, step: str, subject: str = "") -> None:
        if step not in STEPS:
            raise ValueError(step)
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO journal VALUES (?, ?, ?, NULL)", (step, subject, time.time()))

    def end(self, step: str, subject: str = "") -> None:
        with self.db() as db:
            db.execute("UPDATE journal SET ended=? WHERE step=? AND subject=?", (time.time(), step, subject))

    def open_steps(self) -> list[tuple[str, str]]:
        with self.db() as db:
            return [(str(a), str(b)) for a, b in db.execute(
                "SELECT step, subject FROM journal WHERE ended IS NULL ORDER BY began")]

    def done_revisions(self) -> dict[str, str]:
        with self.db() as db:
            return dict(db.execute("SELECT source_id, commit_hash FROM revisions"))

    def progress(self) -> dict[str, int]:
        """Revisions committed and files that failed, counted without loading them."""
        with self.db() as db:
            return {"done": db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0],
                    "failed": db.execute("SELECT COUNT(*) FROM items WHERE state='failed'").fetchone()[0]}

    def done(self, source_id: str, commit_hash: str) -> None:
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO revisions VALUES (?, ?)", (source_id, commit_hash))


def known(repo_root: Path) -> list[str]:
    folder = base(repo_root)
    return sorted(p.name for p in folder.glob("mig_*") if ID.fullmatch(p.name) and (p / "plan.json").is_file()) \
        if folder.is_dir() else []
