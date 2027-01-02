"""What each integrations operation takes. `root` is the repository the command found, as text."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Nothing:
    pass


# --- connections, bridges -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class OneName:
    name: str


@dataclass(frozen=True)
class AddConnection:
    name: str
    kind: str
    url: str = ""
    secret: str = field(default="", repr=False)
    reference: str = ""
    options: dict = field(default_factory=dict)
    allow_private: bool = False
    replace: bool = False


@dataclass(frozen=True)
class ImportLogins:
    folder: str
    wanted: tuple[str, ...] = ()
    only_list: bool = False


@dataclass(frozen=True)
class BridgeTool:
    tool: str
    folder: str
    repo: str | None = None


@dataclass(frozen=True)
class Folder:
    folder: str


# --- plugins -------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SearchPlugins:
    text: str = ""
    label: str = ""
    kind: str = ""
    only_installed: bool = False
    offline: bool = False


@dataclass(frozen=True)
class OnePlugin:
    plugin_id: str
    offline: bool = False


@dataclass(frozen=True)
class LockPlugins:
    path: str


@dataclass(frozen=True)
class InstallPlugins:
    plugin_ids: tuple[str, ...] = ()
    version: str = ""
    lock_path: str | None = None
    allow_unlisted: bool = False


@dataclass(frozen=True)
class UpdatePlugins:
    plugin_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerifyPlugins:
    plugin_id: str | None = None


@dataclass(frozen=True)
class NewPlugin:
    name: str
    publisher: str = ""


# --- webhooks ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AddWebhook:
    url: str
    secret: str = field(repr=False, default="")
    project_id: str | None = None
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True)
class OneWebhook:
    webhook_id: str


@dataclass(frozen=True)
class Deliveries:
    webhook_id: str | None = None
    status: str | None = None
    event_kind: str | None = None
    since: str | None = None
    until: str | None = None
    limit: int = 50
    cursor: str | None = None


@dataclass(frozen=True)
class PurgeDeliveries:
    status: str
    webhook_id: str | None = None


@dataclass(frozen=True)
class OneDelivery:
    delivery_id: int


# --- migrating a project -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class MakePlan:
    location: str
    name: str = ""
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PlanOptions:
    chosen: dict


@dataclass(frozen=True)
class ReadPlan:
    what: str
    root: str


@dataclass(frozen=True)
class PlanViews:
    root: str
    plan: dict
    views: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparedPlan:
    root: str
    plan: dict


@dataclass(frozen=True)
class RunMigration:
    root: str
    migration_id: str
    accept_failed: tuple[str, ...] = ()
    workers: int = 4
    rate: float = 0
    on_secret: str = ""
    if_source_changed: str = "pin"
    preview: bool = False


@dataclass(frozen=True)
class WritePackage:
    plan: dict
    path: str
    encrypt: bool = False
    on_secret: str = ""


@dataclass(frozen=True)
class SeveralProjects:
    locations: tuple[str, ...]
    options: dict
    into: str | None = None
    dry_run: bool = False
    on_secret: str = ""
    workers: int = 4
    rate: float = 0
    accept_failed: tuple[str, ...] = ()
    if_source_changed: str = "pin"
    push_after: bool = False


@dataclass(frozen=True)
class Repository:
    root: str


@dataclass(frozen=True)
class OneMigration:
    root: str
    migration_id: str


@dataclass(frozen=True)
class Hydrate:
    root: str
    path: str = ""


@dataclass(frozen=True)
class ReportMigration:
    root: str
    migration_id: str
    path: str | None = None
    side_by_side: bool = False


@dataclass(frozen=True)
class SyncMigration:
    root: str
    migration_id: str
    two_way: bool = False
    conflicts: str = "branch"
    on_secret: str = ""


@dataclass(frozen=True)
class Suggest:
    root: str
    migration_id: str


@dataclass(frozen=True)
class DiscoverFolder:
    path: str = "."


@dataclass(frozen=True)
class ScanComputer:
    folders: tuple[str, ...] = ()
    only: bool = False


@dataclass(frozen=True)
class InspectSource:
    location: str
    name: str = ""
    connection: str = ""


@dataclass(frozen=True)
class WriteOut:
    root: str
    kind: str
    dest: str
    ref: str = "HEAD"
    overwrite: bool = False
    dry_run: bool = False
    connection: str = ""
    experiment: str = ""
    allow_private: bool = False


# --- checking and certificates -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class CheckMigration:
    root: str
    migration_id: str
    against_source: bool = False


@dataclass(frozen=True)
class OneCertificate:
    what: str


@dataclass(frozen=True)
class VerifyCertificate:
    what: str
    key: str | None = None
    in_repo: bool = False
    against_source: bool = False


@dataclass(frozen=True)
class ExportCertificate:
    what: str
    target: str
    hide_names: bool = False
    as_page: bool = False
    overwrite: bool = False


# --- a new machine -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ExportTransfer:
    dest: str
    include_secrets: bool = False
    include_claude: bool = True
    only: tuple[str, ...] = ()
    allow_dirty: bool = False
    registry_backup: bool = False
    dry_run: bool = False


@dataclass(frozen=True)
class ImportTransfer:
    source: str
    repo: str
    home: str | None = None
    yes: bool = False
    dry_run: bool = False


@dataclass(frozen=True)
class VerifyTransfer:
    manifest: str
    repo: str
    home: str | None = None


# --- the organisation ----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ShareConnection:
    name: str
    limits: dict = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoverOrg:
    address: str
    connection: str | None = None


@dataclass(frozen=True)
class CreateBatch:
    name: str
    window: str | None = None
    parallel: int | None = None


@dataclass(frozen=True)
class OneBatch:
    batch_id: str


@dataclass(frozen=True)
class ScheduleBatch:
    batch_id: str
    window: str | None = None
    parallel: int | None = None


@dataclass(frozen=True)
class AddJob:
    batch_id: str
    source: str
    target: str
    connection: str | None = None
    plan_file: str | None = None
    repeat: int | None = None


@dataclass(frozen=True)
class ListJobs:
    batch_id: str | None = None
    state: str | None = None


@dataclass(frozen=True)
class OneJob:
    job_id: str


@dataclass(frozen=True)
class ApproveJob:
    job_id: str
    plan_hash: str


@dataclass(frozen=True)
class MoveJob:
    job_id: str
    to: str


@dataclass(frozen=True)
class AssignJob:
    job_id: str
    owner: str


@dataclass(frozen=True)
class Summary:
    batch_id: str = ""


@dataclass(frozen=True)
class OrgCertificate:
    certificate_id: str
    target: str | None = None


@dataclass(frozen=True)
class MapUser:
    source: str
    foreign_user: str
    username: str


@dataclass(frozen=True)
class ApplyPermissions:
    job_id: str
    only: str | None = None


@dataclass(frozen=True)
class RunWorker:
    server: str
    token: str = field(default="", repr=False)
    work: str | None = None
    name: str = ""
    once: bool = False
    region: str = ""


@dataclass(frozen=True)
class ImportCheckpoint:
    kind: str  # pytorch | lightning | transformers
    path: str
    tag: str | None = None


@dataclass(frozen=True)
class ImportRun:
    run_id: str
    tracking_uri: str | None = None
    tag: str | None = None
