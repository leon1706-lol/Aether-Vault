"""What the system area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"system.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"system.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


N = contracts.Nothing

CONNECT_STORAGE = _changes("connect_storage", "service.storage:connect", contracts.ConnectStorage,
                           "network", "writes_registry")
TEST_STORAGE = _reads("test_storage", "service.storage:check_bucket", N, "network")
STORAGE_STATUS = _reads("storage_status", "service.storage:status", N, "network")
MIGRATE_STORAGE = _changes("migrate_storage", "service.storage:migrate", contracts.MigrateStorage,
                           "network", "writes_registry", "deletes")
COLD_STORAGE = _changes("cold_storage", "service.storage:cold", contracts.ColdStorage, "network", "writes_registry")
DISCONNECT_STORAGE = _changes("disconnect_storage", "service.storage:disconnect", N, "network", "writes_registry")

DEVICE_ID = _reads("device_id", "service.device:identity", N)
SHOW_HARDWARE = _reads("show_hardware", "service.machine:show", N)
VERIFY_HARDWARE = _changes("verify_hardware", "service.machine:verify", contracts.VerifyHardware,
                           "writes_files", "runs_code")
HARDWARE_PROFILE = _changes("hardware_profile", "service.machine:profile", contracts.Profile, "writes_files")

SHOW_EDITION = _reads("show_edition", "service.edition:describe", N)
SET_EDITION = _changes("set_edition", "service.edition:choose", contracts.SetEdition, "writes_files")
INSTALL_MAIN = _changes("install_main", "service.edition:install_main", N, "network", "writes_files", "runs_code",
                        cost="download")
CHECK_UPGRADE = _reads("check_upgrade", "service.upgrade:check", N)
APPLY_UPGRADE = _changes("apply_upgrade", "service.upgrade:apply", N, "writes_files", "writes_vault")

CAPABILITIES = _reads("capabilities", "service.capabilities:report", N, "network")

QUIET_STATUS = _reads("quiet_status", "service.quiet:status", N)
QUIET_ON = _changes("quiet_on", "service.quiet:turn_on", contracts.QuietOn, "writes_files")
QUIET_OFF = _changes("quiet_off", "service.quiet:turn_off", N, "writes_files")
QUIET_AUTO = _changes("quiet_auto", "service.quiet:automatic", contracts.QuietPrograms, "writes_files")

SYNC_DOCS = _changes("sync_docs", "service.docs_sync:refresh", contracts.SyncDocs, "writes_files", "runs_code")

AREA = Area(
    name="system",
    edition="lite",
    commands=(
        Command("capabilities", "capabilities", module="command.capabilities"),
        Command("completion", "completion", module="command.shell"),
        Command("device", "device", "main", "command.device"),
        Command("docs", "docs", "main", "command.docs"),
        Command("edition", "edition", module="command.edition"),
        Command("hardware", "hardware", module="command.machine"),
        Command("help", "help_cmd", module="command.shell"),
        Command("quiet", "quiet", module="command.quiet"),
        Command("storage", "storage", "main", "command.storage"),
        Command("upgrade", "upgrade", module="command.upgrade"),
    ),
    operations=(CONNECT_STORAGE, TEST_STORAGE, STORAGE_STATUS, MIGRATE_STORAGE, COLD_STORAGE, DISCONNECT_STORAGE,
                DEVICE_ID, SHOW_HARDWARE, VERIFY_HARDWARE, HARDWARE_PROFILE, SHOW_EDITION, SET_EDITION, INSTALL_MAIN,
                CHECK_UPGRADE, APPLY_UPGRADE, CAPABILITIES, QUIET_STATUS, QUIET_ON, QUIET_OFF, QUIET_AUTO, SYNC_DOCS),
)
