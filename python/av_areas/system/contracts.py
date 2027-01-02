"""What each system operation takes."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Nothing:
    pass


@dataclass(frozen=True)
class ConnectStorage:
    kind: str
    config: dict


@dataclass(frozen=True)
class MigrateStorage:
    target: str
    keep_old: bool
    batch: int


@dataclass(frozen=True)
class ColdStorage:
    after_days: int | None  # None turns it off


@dataclass(frozen=True)
class VerifyHardware:
    quick: bool = False
    cpu_only: bool = False
    save: bool = False


@dataclass(frozen=True)
class Profile:
    name: str | None = None  # None only shows the active one


@dataclass(frozen=True)
class SetEdition:
    setting: str


@dataclass(frozen=True)
class QuietOn:
    seconds: int = 0  # 0: until switched back


@dataclass(frozen=True)
class QuietPrograms:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


@dataclass(frozen=True)
class SyncDocs:
    check: bool = False


@dataclass(frozen=True)
class Service:
    service: str | None = None  # None: the whole backend


@dataclass(frozen=True)
class StopService:
    service: str | None = None
    force: bool = False


@dataclass(frozen=True)
class Logs:
    service: str | None = None
    tail: int = 100


@dataclass(frozen=True)
class Autostart:
    state: bool | None = None  # None only shows it


@dataclass(frozen=True)
class StartDaemon:
    cli_version: str
    idle_timeout: float | None = None


@dataclass(frozen=True)
class DaemonVersion:
    cli_version: str


@dataclass(frozen=True)
class Watch:
    pattern: str = "*.ckpt"
    interval: float = 10.0
    debounce: float = 5.0
    max_commits: int = 0
    silent_commits: bool = False  # keeps the commit's own messages off the output


@dataclass(frozen=True)
class Doctor:
    cli_version: str
    fix: bool = False
    dry_run: bool = False
    speed: bool = False
    resources: bool = False


@dataclass(frozen=True)
class AskSetup:
    provider: str  # claude or local
    model: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class AskQuestion:
    question: str
    limit: int = 200


@dataclass(frozen=True)
class CodeGraph:
    update: bool = False


@dataclass(frozen=True)
class OpenWebui:
    rebuild: bool = False
