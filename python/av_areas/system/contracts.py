"""What each system operation takes."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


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


# --- AV Driver -------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DriverNamed:
    name: str


@dataclass(frozen=True)
class DriverAt:
    target: str  # a mount (path, name or id) or a file inside one


@dataclass(frozen=True)
class NewAgent:
    name: str
    expires_days: float | None = None
    improver: str | None = None


@dataclass(frozen=True)
class AccessRule:
    agent: str
    mount: str
    allow: bool
    mode: str | None = None


@dataclass(frozen=True)
class WorkloadLimits:
    name: str
    bandwidth_mbps: float | None = None
    cache_gb: float | None = None
    pattern: str | None = None


@dataclass(frozen=True)
class WorkloadTraining:
    name: str
    pattern: str
    target: str | None = None  # a running mount to tell as well
    seed: int | None = None
    shards: str | None = None


@dataclass(frozen=True)
class DriverPurge:
    purge_cache: bool = False


@dataclass(frozen=True)
class DriverModuleNames:
    names: tuple[str, ...] = ()  # empty: all of the default ones


@dataclass(frozen=True)
class DriverSwitchOff:
    free_cache: bool = False


@dataclass(frozen=True)
class DriverLogLines:
    lines: int = 50


@dataclass(frozen=True)
class DriverSettings:
    profile: str | None
    sets: dict


@dataclass(frozen=True)
class DriverLearning:
    action: str  # on, off or clear


@dataclass(frozen=True)
class CachePin:
    name: str
    digests: tuple[str, ...]
    ttl: float | None = None


@dataclass(frozen=True)
class CacheUnpin:
    name: str
    digests: tuple[str, ...] = ()


@dataclass(frozen=True)
class CacheQuota:
    scope: str
    amount: int | None = None
    remove: bool = False


@dataclass(frozen=True)
class CachePriority:
    digests: tuple[str, ...]
    priority: int
    repo: str | None = None
    ref: str | None = None
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class InspectFile:
    path: str
    repo: str = "."
    ref: str | None = None


@dataclass(frozen=True)
class CacheWarm:
    repo: str
    ref: str | None = None
    paths: tuple[str, ...] = ()
    layers: tuple[str, ...] = ()
    archives: bool = False


@dataclass(frozen=True)
class ContainerJob:
    image: str
    repo: str
    ref: str = "HEAD"
    mode: str = "auto"
    engine: str | None = None
    helper_image: str | None = None
    options: dict | None = None
    at: str = ""
    command: tuple[str, ...] = ()
    engine_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContainerCleanup:
    job: str | None = None
    everything: bool = False
    engine: str | None = None


@dataclass(frozen=True)
class PodManifest:
    server: str
    ref: str = "main"
    project: str | None = None
    service_account: str = "default"
    at: str = "/data"
    image: str = "busybox:1.36"


@dataclass(frozen=True)
class ClusterContext:
    context: str | None = None


@dataclass(frozen=True)
class KernelAction:
    action: str  # install or remove
    source: str | None = None


@dataclass(frozen=True)
class KernelSteps:
    plan: dict  # what kernel_plan answered and the person confirmed


@dataclass(frozen=True)
class DriverRepair:
    repo: str | None = None  # None: every watched repository


@dataclass(frozen=True)
class JobSeal:
    repo: str
    ref: str
    out: str
    days: float = 30.0


@dataclass(frozen=True)
class JobRun:
    bundle: str
    command: tuple[str, ...]
    repo: str | None = None
    at: str | None = None
    require_signed: bool = False
    signer: str | None = None


@dataclass(frozen=True)
class JobCheck:
    bundle: str
    repo: str | None = None
    require_signed: bool = False
    signer: str | None = None


@dataclass(frozen=True)
class JobBundle:
    bundle: str


@dataclass(frozen=True)
class PeerListen:
    address: str


@dataclass(frozen=True)
class PeerCode:
    code: str


@dataclass(frozen=True)
class PeerPair:
    code: str
    at: str = ""


@dataclass(frozen=True)
class PeerRepository:
    path: str


@dataclass(frozen=True)
class FabricCreate:
    listen: str
    name: str = ""
    copies: int = 2


@dataclass(frozen=True)
class FabricJoin:
    listen: str
    token: str = ""
    registry: str = ""
    name: str = ""


@dataclass(frozen=True)
class WorkloadIssuer:
    name: str
    issuer: str
    audience: str = "aether-vault"
    jwks_uri: str | None = None
    jwks: dict | None = None


@dataclass(frozen=True)
class WorkloadBinding:
    issuer: str
    namespace: str
    service_account: str
    project_id: str
    limits: dict | None = None


@dataclass(frozen=True)
class MountProfile:
    name: str
    project_id: str
    refs: tuple[str, ...]
    mode: str = "read-only"
    limits: dict | None = None


@dataclass(frozen=True)
class DriverBenchmark:
    quick: bool = False
    runs: int | None = None
    plan_data: bool = False
    save_json: str | None = None
    markdown_path: str | None = None
    budgets: str | None = None


@dataclass(frozen=True)
class AddressLookup:
    url: str
    repo: str | None = None
    ref: str | None = None
    require_pinned: bool = False


@dataclass(frozen=True)
class AddressOpen:
    url: str
    target: str | None = None  # None: the bytes go to the caller's stream
    repo: str | None = None
    ref: str | None = None
    require_pinned: bool = False


@dataclass(frozen=True)
class ModelSwitch:
    session: str
    ref: str


@dataclass(frozen=True)
class MetricsSetting:
    listen: str | None = None
    off: bool = False


@dataclass(frozen=True)
class FsMount:
    path: str
    repo: str | None = None
    ref: str | None = None
    mode: str = "read-only"
    all_versions: bool = False
    checkpoints: str | None = None
    settle: float | None = None
    diff: str | None = None
    source: str | None = None
    allow_private: bool = False
    layout: str | None = None
    layout_name: str | None = None
    workload: str | None = None
    guarantee: str = "on-demand"
    adapter: str | None = None
    allow_unverified_commit: bool = False
    name: str | None = None
    labels: tuple[str, ...] = ()
    archives: bool = False
    rename_conflicts: bool = False
    cache_limit: str | None = None
    bandwidth: str | None = None
    system: bool = False
    confirmed: bool = False  # --yes, needed for a mount other users can see
    temporary: bool = False
    sync: bool = False
    profile_name: str | None = None
    allow_protected: bool = False
    unsent_limit: str | None = None
    mode_given: bool = False  # the mode was asked for, so a profile does not replace it


@dataclass(frozen=True)
class FsUnmount:
    target: str
    discard: bool = False


@dataclass(frozen=True)
class FsSync:
    target: str
    wait: bool = False


@dataclass(frozen=True)
class FsAdopt:
    target: str
    into: str
    message: str
    branch: str | None = None
    push: bool = False


@dataclass(frozen=True)
class FsStatus:
    target: str | None = None  # None: every mount


@dataclass(frozen=True)
class FsPlan:
    repo: str = "."
    ref: str | None = None
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class FsVerifyReceipt:
    file: str
    repo: str | None = None


@dataclass(frozen=True)
class FsReceipt:
    target: str
    out: str | None = None
    sign: bool = False
    run_id: str | None = None


@dataclass(frozen=True)
class FsCommit:
    target: str
    message: str
    branch: str | None = None
    push: bool = False
    allow_open: bool = False
    into: str | None = None


@dataclass(frozen=True)
class FsRestore:
    target: str
    point: int | None = None  # None: the newest


# --- av update -------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AutoUpdate:
    enabled: bool


@dataclass(frozen=True)
class BackendSource:
    source_root: Path  # where a source checkout's compose file would be


@dataclass(frozen=True)
class BackendRestart:
    source_root: Path
    old_image_ids: list  # removed once the new containers run
