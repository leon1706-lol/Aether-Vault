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

BACKEND_STATUS = _reads("backend_status", "service.backend:show", contracts.Service, "network")
START_BACKEND = _changes("start_backend", "service.backend:bring_up", contracts.Service, "network", "runs_code",
                         cost="download")
STOP_BACKEND = _changes("stop_backend", "service.backend:bring_down", contracts.StopService, "runs_code")
RESTART_BACKEND = _changes("restart_backend", "service.backend:again", contracts.StopService, "network", "runs_code")
BACKEND_LOGS = _reads("backend_logs", "service.backend:last_lines", contracts.Logs)
BACKEND_AUTOSTART = _changes("backend_autostart", "service.backend:autostart", contracts.Autostart, "writes_files")

START_DAEMON = _changes("start_daemon", "service.daemon:start", contracts.StartDaemon, "writes_files", "runs_code")
STOP_DAEMON = _changes("stop_daemon", "service.daemon:stop", contracts.DaemonVersion, "writes_files", "runs_code")
DAEMON_STATUS = _reads("daemon_status", "service.daemon:status", contracts.DaemonVersion)
WATCH = _changes("watch", "service.watch:watch", contracts.Watch, "writes_vault", repeatable=False)
DOCTOR = _changes("doctor", "service.doctor:diagnose", contracts.Doctor, "network", "writes_files", "writes_vault",
                  "deletes")
ASK_SETUP = _changes("ask_setup", "service.ask:configure", contracts.AskSetup, "writes_files")
ASK_OFF = _changes("ask_off", "service.ask:disable", N, "deletes")
ASK_STATUS = _reads("ask_status", "service.ask:status", N)
ASK_PREVIEW = _reads("ask_preview", "service.ask:preview", contracts.AskQuestion)
ASK = _changes("ask", "service.ask:answer", contracts.AskQuestion, "reads", "network", cost="money")
CODE_GRAPH = _changes("code_graph", "service.graph_vault:write", contracts.CodeGraph, "writes_files")
OPEN_WEBUI = _changes("open_webui", "service.webui:start", contracts.OpenWebui, "network", "runs_code")

# AV Driver
CREATE_DRIVER_AGENT = _changes("create_driver_agent", "service.driver_access:create_agent", contracts.NewAgent,
                               "writes_files", repeatable=False)
DRIVER_AGENTS = _reads("driver_agents", "service.driver_access:agents", N)
REVOKE_DRIVER_AGENT = _changes("revoke_driver_agent", "service.driver_access:revoke_agent", contracts.DriverNamed,
                               "writes_files", "deletes")
SET_DRIVER_RULE = _changes("set_driver_rule", "service.driver_access:set_rule", contracts.AccessRule, "writes_files")
DRIVER_RULES = _reads("driver_rules", "service.driver_access:rules", N)
REGISTER_WORKLOAD = _changes("register_workload", "service.driver_access:register", contracts.WorkloadLimits,
                             "writes_files")
LIST_WORKLOADS = _reads("list_workloads", "service.driver_access:workloads", N)
SHOW_WORKLOAD = _reads("show_workload", "service.driver_access:show_workload", contracts.DriverNamed)
SET_WORKLOAD_LIMITS = _changes("set_workload_limits", "service.driver_access:set_limits", contracts.WorkloadLimits,
                               "writes_files")
TRAIN_WORKLOAD = _changes("train_workload", "service.driver_access:train", contracts.WorkloadTraining, "writes_files")
REMOVE_WORKLOAD = _changes("remove_workload", "service.driver_access:remove_workload", contracts.DriverNamed,
                           "writes_files", "deletes")
DRIVER_STATUS = _reads("driver_status", "service.driver_base:status", N)
INSTALL_DRIVER_PACKAGE = _changes("install_driver_package", "service.driver_base:install_package", N,
                                  "network", "writes_files", "runs_code")
INSTALL_DRIVER = _changes("install_driver", "service.driver_base:install", N, "writes_files")
UNINSTALL_DRIVER = _changes("uninstall_driver", "service.driver_base:uninstall", contracts.DriverPurge,
                            "writes_files", "deletes")
ENABLE_DRIVER = _changes("enable_driver", "service.driver_base:enable", contracts.DriverModuleNames, "writes_files")
DISABLE_DRIVER = _changes("disable_driver", "service.driver_base:disable", contracts.DriverModuleNames, "writes_files")
DRIVER_MODULES = _reads("driver_modules", "service.driver_base:modules", N)
DRIVER_OFF = _changes("driver_off", "service.driver_base:switch_off", contracts.DriverSwitchOff,
                      "writes_files", "deletes")
DRIVER_ON = _changes("driver_on", "service.driver_base:switch_on", N, "writes_files")
START_DRIVER = _changes("start_driver", "service.driver_base:start", N, "runs_code")
STOP_DRIVER = _changes("stop_driver", "service.driver_base:stop", N, "runs_code")
RESTART_DRIVER = _changes("restart_driver", "service.driver_base:restart", N, "runs_code")
DRIVER_LOGS = _reads("driver_logs", "service.driver_base:logs", contracts.DriverLogLines)
DRIVER_CONFIGURATION = _reads("driver_configuration", "service.driver_base:configuration", N)
CONFIGURE_DRIVER = _changes("configure_driver", "service.driver_base:configure", contracts.DriverSettings,
                            "writes_files")
DRIVER_HARDWARE = _reads("driver_hardware", "service.driver_base:hardware", N)
TUNE_DRIVER = _changes("tune_driver", "service.driver_base:tune_hardware", N, "writes_files", "runs_code")
DRIVER_LEARNING = _reads("driver_learning", "service.driver_base:learning", N)
SET_DRIVER_LEARNING = _changes("set_driver_learning", "service.driver_base:set_learning", contracts.DriverLearning,
                               "writes_files", "deletes")
DRIVER_CAPABILITIES = _reads("driver_capabilities", "service.driver_base:capabilities", N, "network")
DRIVER_DOCTOR = _reads("driver_doctor", "service.driver_base:doctor", N, "network")
FIX_DRIVER = _changes("fix_driver", "service.driver_base:doctor_fix", N, "network", "writes_files", "deletes")
CACHE_STATS = _reads("cache_stats", "service.driver_cache:stats", N)
CLEAR_CACHE = _changes("clear_cache", "service.driver_cache:clear", N, "deletes")
VERIFY_CACHE = _changes("verify_cache", "service.driver_cache:verify", N, "writes_files")
PIN_CACHE = _changes("pin_cache", "service.driver_cache:pin", contracts.CachePin, "writes_files")
UNPIN_CACHE = _changes("unpin_cache", "service.driver_cache:unpin", contracts.CacheUnpin, "writes_files")
CACHE_QUOTA = _reads("cache_quota", "service.driver_cache:quota", contracts.DriverNamed)
SET_CACHE_QUOTA = _changes("set_cache_quota", "service.driver_cache:set_quota", contracts.CacheQuota, "writes_files")
CACHE_PRIORITY = _changes("cache_priority", "service.driver_cache:priority", contracts.CachePriority,
                          "network", "writes_files")
INSPECT_FILE = _reads("inspect_file", "service.driver_cache:inspect_file", contracts.InspectFile, "network")
WARM_CACHE = _changes("warm_cache", "service.driver_cache:warm", contracts.CacheWarm, "network", "writes_files")
RUN_CONTAINER = _changes("run_container", "service.driver_containers:run_container", contracts.ContainerJob,
                         "network", "runs_code", repeatable=False)
MOUNT_CONTAINER = _changes("mount_container", "service.driver_containers:mount_container", contracts.ContainerJob,
                           "network", "writes_files", "runs_code", repeatable=False)
CLEAN_CONTAINERS = _changes("clean_containers", "service.driver_containers:cleanup", contracts.ContainerCleanup,
                            "runs_code", "deletes")
POD_MANIFEST = _reads("pod_manifest", "service.driver_containers:manifest", contracts.PodManifest)
CLUSTER_STATUS = _reads("cluster_status", "service.driver_containers:cluster_status", contracts.ClusterContext,
                        "network")
INSTALL_MENU = _changes("install_menu", "service.driver_integration:install_menu", N, "writes_files")
REMOVE_MENU = _changes("remove_menu", "service.driver_integration:remove_menu", N, "writes_files", "deletes")
KERNEL_STATUS = _reads("kernel_status", "service.driver_integration:kernel_status", N)
KERNEL_PLAN = _reads("kernel_plan", "service.driver_integration:kernel_plan", contracts.KernelAction)
CHANGE_KERNEL = _changes("change_kernel", "service.driver_integration:kernel_change", contracts.KernelSteps,
                         "writes_files", "runs_code")
REPAIR_STATUS = _reads("repair_status", "service.driver_integration:repair_status", N)
REPAIR_NOW = _changes("repair_now", "service.driver_integration:repair_run", contracts.DriverRepair,
                      "network", "writes_files")
REPAIR_ON = _changes("repair_on", "service.driver_integration:repair_on", N, "writes_files")
REPAIR_OFF = _changes("repair_off", "service.driver_integration:repair_off", N, "writes_files")
SAFE_MODE_STATUS = _reads("safe_mode_status", "service.driver_integration:safe_mode_status", N)
LEAVE_SAFE_MODE = _changes("leave_safe_mode", "service.driver_integration:leave_safe_mode", N, "writes_files")
SEAL_JOB = _changes("seal_job", "service.driver_jobs:seal", contracts.JobSeal,
                    "network", "writes_files", repeatable=False)
RUN_JOB = _changes("run_job", "service.driver_jobs:run_job", contracts.JobRun,
                   "network", "writes_files", "runs_code", repeatable=False)
VERIFY_JOB = _reads("verify_job", "service.driver_jobs:verify", contracts.JobCheck, "network")
RELEASE_JOB = _changes("release_job", "service.driver_jobs:release", contracts.JobBundle, "writes_files", "deletes")
LISTEN_PEERS = _changes("listen_peers", "service.driver_peers:listen", contracts.PeerListen, "network", "writes_files")
PEER_CODE = _changes("peer_code", "service.driver_peers:pairing_code", N, "network", "writes_files", repeatable=False)
PEER_OFFER = _reads("peer_offer", "service.driver_peers:offer", contracts.PeerCode, "network")
PAIR_PEER = _changes("pair_peer", "service.driver_peers:pair", contracts.PeerPair,
                     "network", "writes_files", repeatable=False)
LIST_PEERS = _reads("list_peers", "service.driver_peers:peers", N)
SHARE_WITH_PEERS = _changes("share_with_peers", "service.driver_peers:share", contracts.PeerRepository, "writes_files")
UNSHARE_WITH_PEERS = _changes("unshare_with_peers", "service.driver_peers:unshare", contracts.DriverNamed,
                              "writes_files")
REVOKE_PEER = _changes("revoke_peer", "service.driver_peers:revoke", contracts.DriverNamed, "writes_files", "deletes")
CREATE_FABRIC = _changes("create_fabric", "service.driver_peers:create_fabric", contracts.FabricCreate,
                         "network", "writes_files")
FABRIC_TOKEN = _changes("fabric_token", "service.driver_peers:fabric_token", N,
                        "network", "writes_files", repeatable=False)
JOIN_FABRIC = _changes("join_fabric", "service.driver_peers:join_fabric", contracts.FabricJoin,
                       "network", "writes_files")
FABRIC_STATUS = _reads("fabric_status", "service.driver_peers:fabric_status", N, "network")
REVOKE_NODE = _changes("revoke_node", "service.driver_peers:revoke_node", contracts.DriverNamed,
                       "network", "writes_files", "deletes")
LEAVE_FABRIC = _changes("leave_fabric", "service.driver_peers:leave_fabric", N, "network", "writes_files", "deletes")
DRIVER_POLICY = _reads("driver_policy", "service.driver_registry:policy", N, "network")
ADD_ISSUER = _changes("add_issuer", "service.driver_registry:add_issuer", contracts.WorkloadIssuer,
                      "network", "writes_registry", repeatable=False)
LIST_ISSUERS = _reads("list_issuers", "service.driver_registry:issuers", N, "network")
REMOVE_ISSUER = _changes("remove_issuer", "service.driver_registry:remove_issuer", contracts.DriverNamed,
                         "network", "writes_registry", "deletes")
BIND_WORKLOAD = _changes("bind_workload", "service.driver_registry:bind", contracts.WorkloadBinding,
                         "network", "writes_registry", repeatable=False)
LIST_BINDINGS = _reads("list_bindings", "service.driver_registry:bindings", N, "network")
UNBIND_WORKLOAD = _changes("unbind_workload", "service.driver_registry:unbind", contracts.DriverNamed,
                           "network", "writes_registry", "deletes")
SET_MOUNT_PROFILE = _changes("set_mount_profile", "service.driver_registry:set_profile", contracts.MountProfile,
                             "network", "writes_registry")
LIST_MOUNT_PROFILES = _reads("list_mount_profiles", "service.driver_registry:profiles", N, "network")
REMOVE_MOUNT_PROFILE = _changes("remove_mount_profile", "service.driver_registry:remove_profile", contracts.DriverNamed,
                                "network", "writes_registry", "deletes")
BENCHMARK_DRIVER = _changes("benchmark_driver", "service.driver_serve:benchmark", contracts.DriverBenchmark,
                            "writes_files", "runs_code")
RESOLVE_ADDRESS = _reads("resolve_address", "service.driver_serve:resolve_address", contracts.AddressLookup, "network")
OPEN_ADDRESS = _changes("open_address", "service.driver_serve:open_address", contracts.AddressOpen,
                        "network", "writes_files", repeatable=False)
LIST_MODEL_SESSIONS = _reads("list_model_sessions", "service.driver_serve:models", N)
SWITCH_MODEL = _changes("switch_model", "service.driver_serve:switch_model", contracts.ModelSwitch, "runs_code")
RELEASE_MODEL = _changes("release_model", "service.driver_serve:release_model", contracts.DriverNamed, "runs_code")
DRIVER_METRICS = _reads("driver_metrics", "service.driver_serve:metrics", N)
SET_METRICS = _changes("set_metrics", "service.driver_serve:set_metrics", contracts.MetricsSetting, "writes_files")
FS_MOUNT = _changes("fs_mount", "service.driver_fs:mount", contracts.FsMount,
                    "network", "writes_files", repeatable=False)
FS_UNMOUNT = _changes("fs_unmount", "service.driver_fs:unmount", contracts.FsUnmount, "writes_files", "deletes")
FS_SYNC = _changes("fs_sync", "service.driver_fs:sync", contracts.FsSync, "network", "writes_files", "writes_vault")
FS_REFRESH = _changes("fs_refresh", "service.driver_fs:refresh", contracts.DriverAt, "network", "writes_files")
FS_ADOPT = _changes("fs_adopt", "service.driver_fs:adopt", contracts.FsAdopt,
                    "network", "writes_vault", repeatable=False)
FS_MOUNTS = _reads("fs_mounts", "service.driver_fs:mounts", N)
FS_STATUS = _reads("fs_status", "service.driver_fs:mount_status", contracts.FsStatus)
FS_PLAN = _reads("fs_plan", "service.driver_fs:plan", contracts.FsPlan, "network")
FS_VERIFY_RECEIPT = _reads("fs_verify_receipt", "service.driver_fs:verify_receipt", contracts.FsVerifyReceipt,
                           "network")
FS_RECEIPT = _changes("fs_receipt", "service.driver_fs:receipt", contracts.FsReceipt, "writes_files", "writes_vault")
FS_DIFF = _reads("fs_diff", "service.driver_fs:overlay_diff", contracts.DriverAt)
FS_COMMIT = _changes("fs_commit", "service.driver_fs:overlay_commit", contracts.FsCommit,
                     "network", "writes_vault", repeatable=False)
FS_WHY = _reads("fs_why", "service.driver_fs:why", contracts.DriverAt)
FS_PROVENANCE = _reads("fs_provenance", "service.driver_fs:provenance", contracts.DriverAt)
FS_RESTORE_POINTS = _reads("fs_restore_points", "service.driver_fs:restore_points", contracts.DriverAt)
FS_NEW_RESTORE_POINT = _changes("fs_new_restore_point", "service.driver_fs:create_restore_point", contracts.DriverAt,
                                "writes_files", repeatable=False)
FS_RESTORE = _changes("fs_restore", "service.driver_fs:restore", contracts.FsRestore, "writes_files")
FS_DISCARD = _changes("fs_discard", "service.driver_fs:discard", contracts.DriverAt, "writes_files", "deletes")

DRIVER = (CREATE_DRIVER_AGENT, DRIVER_AGENTS, REVOKE_DRIVER_AGENT, SET_DRIVER_RULE, DRIVER_RULES,
          REGISTER_WORKLOAD, LIST_WORKLOADS, SHOW_WORKLOAD, SET_WORKLOAD_LIMITS, TRAIN_WORKLOAD, REMOVE_WORKLOAD,
          DRIVER_STATUS, INSTALL_DRIVER_PACKAGE, INSTALL_DRIVER, UNINSTALL_DRIVER, ENABLE_DRIVER, DISABLE_DRIVER,
          DRIVER_MODULES, DRIVER_OFF, DRIVER_ON, START_DRIVER, STOP_DRIVER, RESTART_DRIVER, DRIVER_LOGS,
          DRIVER_CONFIGURATION, CONFIGURE_DRIVER, DRIVER_HARDWARE, TUNE_DRIVER, DRIVER_LEARNING,
          SET_DRIVER_LEARNING, DRIVER_CAPABILITIES, DRIVER_DOCTOR, FIX_DRIVER, CACHE_STATS, CLEAR_CACHE,
          VERIFY_CACHE, PIN_CACHE, UNPIN_CACHE, CACHE_QUOTA, SET_CACHE_QUOTA, CACHE_PRIORITY, INSPECT_FILE,
          WARM_CACHE, RUN_CONTAINER, MOUNT_CONTAINER, CLEAN_CONTAINERS, POD_MANIFEST, CLUSTER_STATUS, INSTALL_MENU,
          REMOVE_MENU, KERNEL_STATUS, KERNEL_PLAN, CHANGE_KERNEL, REPAIR_STATUS, REPAIR_NOW, REPAIR_ON, REPAIR_OFF,
          SAFE_MODE_STATUS, LEAVE_SAFE_MODE, SEAL_JOB, RUN_JOB, VERIFY_JOB, RELEASE_JOB, LISTEN_PEERS, PEER_CODE,
          PEER_OFFER, PAIR_PEER, LIST_PEERS, SHARE_WITH_PEERS, UNSHARE_WITH_PEERS, REVOKE_PEER, CREATE_FABRIC,
          FABRIC_TOKEN, JOIN_FABRIC, FABRIC_STATUS, REVOKE_NODE, LEAVE_FABRIC, DRIVER_POLICY, ADD_ISSUER,
          LIST_ISSUERS, REMOVE_ISSUER, BIND_WORKLOAD, LIST_BINDINGS, UNBIND_WORKLOAD, SET_MOUNT_PROFILE,
          LIST_MOUNT_PROFILES, REMOVE_MOUNT_PROFILE, BENCHMARK_DRIVER, RESOLVE_ADDRESS, OPEN_ADDRESS,
          LIST_MODEL_SESSIONS, SWITCH_MODEL, RELEASE_MODEL, DRIVER_METRICS, SET_METRICS, FS_MOUNT, FS_UNMOUNT,
          FS_SYNC, FS_REFRESH, FS_ADOPT, FS_MOUNTS, FS_STATUS, FS_PLAN, FS_VERIFY_RECEIPT, FS_RECEIPT, FS_DIFF,
          FS_COMMIT, FS_WHY, FS_PROVENANCE, FS_RESTORE_POINTS, FS_NEW_RESTORE_POINT, FS_RESTORE, FS_DISCARD)

# av update
CHECK_UPDATE = _reads("check_update", "service.update:check", N, "network")
LIST_RELEASES = _reads("list_releases", "service.update:versions", N, "network")
SET_AUTO_UPDATE = _changes("set_auto_update", "service.update:set_auto_update", contracts.AutoUpdate, "writes_files")
UPGRADE_PACKAGE = _changes("upgrade_package", "service.update:upgrade_package", N,
                           "network", "writes_files", "runs_code")
CHECK_BACKEND_UPDATE = _changes("check_backend_update", "service.update:check_backend", contracts.BackendSource,
                                "network", "writes_files", "runs_code")
RESTART_UPDATED_BACKEND = _changes("restart_updated_backend", "service.update:restart_backend", contracts.BackendRestart,
                                   "runs_code", "deletes")

UPDATES = (CHECK_UPDATE, LIST_RELEASES, SET_AUTO_UPDATE, UPGRADE_PACKAGE, CHECK_BACKEND_UPDATE,
          RESTART_UPDATED_BACKEND)

AREA = Area(
    name="system",
    edition="lite",
    needs=("governance",),  # which secrets a .env file exposes
    sdk="sdk.repo:Methods",
    commands=(
        Command("ask", "ask_command", "main", "command.ask"),
        Command("backend", "backend", "main", "command.backend"),
        Command("benchmark", "benchmark", "main", "command.devtools"),
        Command("capabilities", "capabilities", module="command.capabilities"),
        Command("update", "update", module="command.update"),
        Command("completion", "completion", module="command.shell"),
        Command("daemon", "daemon", module="command.daemon"),
        Command("device", "device", "main", "command.device"),
        Command("docs", "docs", "main", "command.docs"),
        Command("doctor", "doctor", module="command.doctor"),
        Command("driver", "driver", module="command.driver",
                main_only=("kubernetes", "policy", "workload bind", "workload bindings", "workload issuer",
                           "workload profile", "workload unbind")),
        Command("edition", "edition", module="command.edition"),
        Command("fs", "fs", module="command.fs", main_options=("mount --profile-name",)),
        Command("graph", "graph", "main", "command.graph"),
        Command("hardware", "hardware", module="command.machine"),
        Command("help", "help_cmd", module="command.shell"),
        Command("prove", "prove_cmd", "main", "command.prove"),
        Command("quiet", "quiet", module="command.quiet"),
        Command("storage", "storage", "main", "command.storage"),
        Command("test", "test_cmd", "main", "command.devtools"),
        Command("upgrade", "upgrade", module="command.upgrade"),
        Command("watch", "watch", "main", "command.watch"),
        Command("webui", "webui_cmd", "main", "command.webui"),
    ),
    operations=(CONNECT_STORAGE, TEST_STORAGE, STORAGE_STATUS, MIGRATE_STORAGE, COLD_STORAGE, DISCONNECT_STORAGE,
                DEVICE_ID, SHOW_HARDWARE, VERIFY_HARDWARE, HARDWARE_PROFILE, SHOW_EDITION, SET_EDITION, INSTALL_MAIN,
                CHECK_UPGRADE, APPLY_UPGRADE, CAPABILITIES, QUIET_STATUS, QUIET_ON, QUIET_OFF, QUIET_AUTO, SYNC_DOCS,
                BACKEND_STATUS, START_BACKEND, STOP_BACKEND, RESTART_BACKEND, BACKEND_LOGS, BACKEND_AUTOSTART,
                START_DAEMON, STOP_DAEMON, DAEMON_STATUS, WATCH, DOCTOR, ASK_SETUP, ASK_OFF, ASK_STATUS,
                ASK_PREVIEW, ASK, CODE_GRAPH, OPEN_WEBUI, *DRIVER, *UPDATES),
)
