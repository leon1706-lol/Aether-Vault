"""What each governance operation takes."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Nothing:
    pass


@dataclass(frozen=True)
class AuditFilters:
    action: str | None = None
    action_prefix: str | None = None
    project_id: str | None = None
    username: str | None = None
    status_code: int | None = None
    outcome: str | None = None
    since: str | None = None
    until: str | None = None


@dataclass(frozen=True)
class ListAudit:
    filters: AuditFilters
    limit: int = 50
    offset: int = 0
    cursor: str | None = None


@dataclass(frozen=True)
class ExportAudit:
    filters: AuditFilters
    fmt: str = "jsonl"
    out_path: str | None = None


@dataclass(frozen=True)
class VerifyAudit:
    since_id: int = 0
    export_path: str | None = None
    public_key_hex: str | None = None
    expect_last_hash: str | None = None
    anchors_path: str | None = None


@dataclass(frozen=True)
class AnchorAudit:
    anchors_path: str


@dataclass(frozen=True)
class PruneAudit:
    before_days: int | None = None
    dry_run: bool = False


@dataclass(frozen=True)
class ExportPack:
    out_path: str


@dataclass(frozen=True)
class VerifyPack:
    pack: str
    public_key: str | None = None


@dataclass(frozen=True)
class SetHold:
    project: str
    reason: str


@dataclass(frozen=True)
class ListHolds:
    released: bool = False


@dataclass(frozen=True)
class OneProject:
    project: str


@dataclass(frozen=True)
class OneItem:
    trash_id: str


@dataclass(frozen=True)
class CreateBackup:
    output_dir: str
    database_url: str | None = None
    data_dir: str | None = None
    db_container: str | None = None
    engine_container: str | None = None
    encrypt: bool | None = None
    sign_key: str | None = None


@dataclass(frozen=True)
class VerifyBackup:
    backup_dir: str


@dataclass(frozen=True)
class RestoreBackup:
    backup_dir: str
    database_url: str | None = None
    data_dir: str | None = None
    db_container: str | None = None
    engine_container: str | None = None
    force: bool = False
    allow_unsigned: bool = False
    trusted_key: str | None = None


@dataclass(frozen=True)
class SealEnv:
    env_file: str = ".env"
    out_path: str = ".env.sealed"
    remove_plain: bool = False


@dataclass(frozen=True)
class UnsealEnv:
    in_path: str = ".env.sealed"
    out_path: str | None = None
    to_stdout: bool = False


@dataclass(frozen=True)
class SecretsState:
    env_file: str = ".env"
    sealed_path: str = ".env.sealed"


@dataclass(frozen=True)
class ExportArchive:
    out_dir: str
    project_id: str | None = None
    resume: bool = True
    sign_key: str | None = None


@dataclass(frozen=True)
class RestoreArchive:
    archive_dir: str
    resume: bool = True
    allow_unsigned: bool = False
    trusted_key: str | None = None


@dataclass(frozen=True)
class OneCommit:
    commit_hash: str


@dataclass(frozen=True)
class ExportSignature:
    commit_hash: str
    out_path: str | None = None


@dataclass(frozen=True)
class VerifyCommit:
    commit_hash: str
    signature_file: str | None = None


@dataclass(frozen=True)
class AddComment:
    target: str
    body: str
    kind: str = "commit"


@dataclass(frozen=True)
class ListComments:
    target: str | None = None
    resolved: bool = False


@dataclass(frozen=True)
class OneComment:
    comment_id: str


@dataclass(frozen=True)
class CommentFeed:
    limit: int = 20


@dataclass(frozen=True)
class AddAlert:
    kind: str
    channel: str
    target: str
    metric: str | None = None
    percent: float | None = None
    direction: str | None = None
    all_projects: bool = False


@dataclass(frozen=True)
class OneAlert:
    alert_id: str
