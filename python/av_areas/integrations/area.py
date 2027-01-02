"""What the integrations area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"integrations.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"integrations.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


def _asks(verb: str, run: str, takes: type) -> Operation:
    return _reads(verb, run, takes, "network")


def _registry(verb: str, run: str, takes: type, *more: str, **rest) -> Operation:
    return _changes(verb, run, takes, "network", "writes_registry", *more, **rest)


# connections
ADD_CONNECTION = _changes("add_connection", "service.connections:add", contracts.AddConnection, "writes_files")
LIST_CONNECTIONS = _reads("list_connections", "service.connections:listing", contracts.Nothing)
SHOW_CONNECTION = _reads("show_connection", "service.connections:show", contracts.OneName)
TEST_CONNECTION = _asks("test_connection", "service.connections:probe", contracts.OneName)
REMOVE_CONNECTION = _changes("remove_connection", "service.connections:remove", contracts.OneName, "writes_files",
                             "deletes", repeatable=False)
IMPORT_LOGINS = _changes("import_logins", "service.connections:take_logins", contracts.ImportLogins, "writes_files")

# bridges
SETUP_BRIDGE = _changes("setup_bridge", "service.bridges:setup", contracts.BridgeTool, "writes_vault", "writes_files",
                        "runs_code")
SERVE_BRIDGE = _changes("serve_bridge", "service.bridges:serve", contracts.Folder, "network", "writes_vault")
BRIDGE_STATUS = _reads("bridge_status", "service.bridges:status", contracts.Folder)
REMOVE_BRIDGE = _changes("remove_bridge", "service.bridges:remove", contracts.BridgeTool, "writes_files", "runs_code")
LFS_AGENT = _changes("lfs_agent", "service.bridges:lfs_agent", contracts.Folder, "writes_vault")

# plugins
SEARCH_PLUGINS = _asks("search_plugins", "service.plugins:search", contracts.SearchPlugins)
PLUGIN_INFO = _asks("plugin_info", "service.plugins:info", contracts.OnePlugin)
LOCK_PLUGINS = _changes("lock_plugins", "service.plugins:lock", contracts.LockPlugins, "writes_files")
INSTALL_PLUGINS = _changes("install_plugins", "service.plugins:install", contracts.InstallPlugins, "network",
                           "writes_files", "runs_code")
UPDATE_PLUGINS = _changes("update_plugins", "service.plugins:update", contracts.UpdatePlugins, "network",
                          "writes_files", "runs_code")
REMOVE_PLUGIN = _changes("remove_plugin", "service.plugins:remove", contracts.OnePlugin, "deletes", repeatable=False)
ENABLE_PLUGIN = _changes("enable_plugin", "service.plugins:enable", contracts.OnePlugin, "writes_files")
DISABLE_PLUGIN = _changes("disable_plugin", "service.plugins:disable", contracts.OnePlugin, "writes_files")
ROLLBACK_PLUGIN = _changes("rollback_plugin", "service.plugins:rollback", contracts.OnePlugin, "writes_files",
                           repeatable=False)
VERIFY_PLUGINS = _reads("verify_plugins", "service.plugins:verify", contracts.VerifyPlugins)
CHECK_PLUGINS = _asks("check_plugins", "service.plugins:doctor", contracts.Nothing)
NEW_PLUGIN = _changes("new_plugin", "service.plugins:new", contracts.NewPlugin, "writes_files", repeatable=False)
TEST_PLUGIN = _changes("test_plugin", "service.plugins:run_tests", contracts.Folder, "runs_code")
PLUGIN_DOCS = _changes("plugin_docs", "service.plugins:docs", contracts.Folder, "writes_files")

# webhooks
ADD_WEBHOOK = _registry("add_webhook", "service.webhooks:add", contracts.AddWebhook, repeatable=False)
LIST_WEBHOOKS = _asks("list_webhooks", "service.webhooks:listing", contracts.Nothing)
REMOVE_WEBHOOK = _registry("remove_webhook", "service.webhooks:remove", contracts.OneWebhook, "deletes",
                           repeatable=False)
PING_WEBHOOK = _registry("ping_webhook", "service.webhooks:ping", contracts.OneWebhook, "publishes")
ENABLE_WEBHOOK = _registry("enable_webhook", "service.webhooks:enable", contracts.OneWebhook)
SHOW_WEBHOOK = _asks("show_webhook", "service.webhooks:show", contracts.OneWebhook)
LIST_DELIVERIES = _asks("list_deliveries", "service.webhooks:deliveries", contracts.Deliveries)
PURGE_DELIVERIES = _registry("purge_deliveries", "service.webhooks:purge", contracts.PurgeDeliveries, "deletes")
REPLAY_DELIVERY = _registry("replay_delivery", "service.webhooks:replay", contracts.OneDelivery, "publishes",
                            repeatable=False)

# looking before moving
LIST_SOURCES = _reads("list_sources", "service.sources:listing", contracts.Nothing)
DISCOVER_FOLDER = _reads("discover_folder", "service.sources:discover", contracts.DiscoverFolder)
SCAN_COMPUTER = _reads("scan_computer", "service.sources:computer", contracts.ScanComputer)
INSPECT_SOURCE = _asks("inspect_source", "service.sources:inspect", contracts.InspectSource)
WRITE_OUT = _changes("write_out", "service.sources:write_out", contracts.WriteOut, "network", "writes_files",
                     "publishes")

# a migration
PLAN_OPTIONS = _reads("plan_options", "service.migrations:options", contracts.PlanOptions)
MAKE_PLAN = _asks("make_plan", "service.migrations:make", contracts.MakePlan)
WRITE_PLAN = _changes("write_plan", "service.migrations:write_plan", contracts.PreparedPlan, "writes_files")
READ_PLAN = _reads("read_plan", "service.migrations:read", contracts.ReadPlan)
PLAN_VIEWS = _reads("plan_views", "service.migrations:views", contracts.PlanViews)
PREPARE_MIGRATION = _changes("prepare_migration", "service.migrations:prepare", contracts.PreparedPlan,
                             "writes_vault")
RUN_MIGRATION = _changes("run_migration", "service.migrations:run", contracts.RunMigration, "network",
                         "writes_vault", "runs_code", cost="download")
RUN_SEVERAL = _changes("run_several", "service.migrations:several", contracts.SeveralProjects, "network",
                       "writes_vault", "runs_code", cost="download")
PENDING_STEPS = _reads("pending_steps", "service.migrations:pending", contracts.OneMigration)
UNFINISHED_MIGRATION = _reads("unfinished_migration", "service.migrations:unfinished", contracts.Repository)
WRITE_PACKAGE = _changes("write_package", "service.migrations:write_package", contracts.WritePackage, "network",
                         "writes_files")
PUSH_MIGRATED = _registry("push_migrated", "service.migrations:push", contracts.Repository)
MIGRATION_STATUS = _reads("migration_status", "service.upkeep:status", contracts.Repository)
SYNC_ROUNDS = _reads("sync_rounds", "service.upkeep:rounds", contracts.OneMigration)
PAUSE_MIGRATION = _changes("pause_migration", "service.upkeep:pause", contracts.OneMigration, "writes_vault")
CANCEL_MIGRATION = _changes("cancel_migration", "service.upkeep:cancel", contracts.OneMigration, "writes_vault",
                            "deletes", repeatable=False)
ROLLBACK_MIGRATION = _changes("rollback_migration", "service.upkeep:rollback", contracts.OneMigration,
                              "writes_vault", "deletes", repeatable=False)
MIGRATION_REPORT = _reads("migration_report", "service.upkeep:report", contracts.ReportMigration)
HYDRATE = _changes("hydrate", "service.upkeep:hydrate", contracts.Hydrate, "network", "writes_files")
SYNC_MIGRATION = _changes("sync_migration", "service.upkeep:sync", contracts.SyncMigration, "network",
                          "writes_vault", "writes_files")
CUTOVER = _changes("cutover", "service.upkeep:cutover", contracts.SyncMigration, "network", "writes_vault",
                   repeatable=False)
SUGGEST_SETUP = _changes("suggest_setup", "service.upkeep:suggestions", contracts.Suggest, "writes_files")
APPLY_SUGGESTIONS = _changes("apply_suggestions", "service.upkeep:apply_suggestions", contracts.Suggest,
                             "writes_vault", "writes_files", repeatable=False)

# checking, certificates, a new machine
CHECK_REFERENCES = _asks("check_references", "service.checks:references", contracts.CheckMigration)
CHECK_MIGRATION = _asks("check_migration", "service.checks:migration", contracts.CheckMigration)
READ_CERTIFICATE = _reads("read_certificate", "service.checks:load", contracts.OneCertificate)
VERIFY_CERTIFICATE = _asks("verify_certificate", "service.checks:certificate", contracts.VerifyCertificate)
EXPORT_CERTIFICATE = _changes("export_certificate", "service.checks:export_certificate", contracts.ExportCertificate,
                              "writes_files")
EXPORT_TRANSFER = _changes("export_transfer", "service.checks:export_transfer", contracts.ExportTransfer,
                           "writes_files", "runs_code")
IMPORT_TRANSFER = _changes("import_transfer", "service.checks:import_transfer", contracts.ImportTransfer,
                           "writes_files")
CHECK_TRANSFER = _reads("check_transfer", "service.checks:transfer", contracts.VerifyTransfer)

# the organisation
SHARE_CONNECTION = _registry("share_connection", "service.organisation:share_connection", contracts.ShareConnection,
                             "publishes")
ORG_CONNECTIONS = _asks("org_connections", "service.organisation:connections", contracts.Nothing)
REMOVE_ORG_CONNECTION = _registry("remove_org_connection", "service.organisation:remove_connection",
                                  contracts.OneName, "deletes", repeatable=False)
DISCOVER_ORG = _asks("discover_org", "service.organisation:find", contracts.DiscoverOrg)
CREATE_BATCH = _registry("create_batch", "service.organisation:create_batch", contracts.CreateBatch, repeatable=False)
LIST_BATCHES = _asks("list_batches", "service.organisation:batches", contracts.Nothing)
SHOW_BATCH = _asks("show_batch", "service.organisation:batch", contracts.OneBatch)
SCHEDULE_BATCH = _registry("schedule_batch", "service.organisation:schedule", contracts.ScheduleBatch)
ADD_JOB = _registry("add_job", "service.organisation:add_job", contracts.AddJob, repeatable=False)
LIST_JOBS = _asks("list_jobs", "service.organisation:jobs", contracts.ListJobs)
SHOW_JOB = _asks("show_job", "service.organisation:job", contracts.OneJob)
JOB_REPORT = _asks("job_report", "service.organisation:job_report", contracts.OneJob)
JOB_TO_APPROVE = _asks("job_to_approve", "service.organisation:job_to_approve", contracts.OneJob)
APPROVE_JOB = _registry("approve_job", "service.organisation:approve", contracts.ApproveJob)
MOVE_JOB = _registry("move_job", "service.organisation:move", contracts.MoveJob, repeatable=False)
ASSIGN_JOB = _registry("assign_job", "service.organisation:assign", contracts.AssignJob)
ORG_SUMMARY = _asks("org_summary", "service.organisation:summary", contracts.Summary)
ORG_CERTIFICATES = _asks("org_certificates", "service.organisation:certificates", contracts.Nothing)
ORG_CERTIFICATE = _changes("org_certificate", "service.organisation:certificate", contracts.OrgCertificate, "network",
                           "writes_files")
ORG_DRY_RUN = _asks("org_dry_run", "service.organisation:dry_run", contracts.Nothing)
MAP_USER = _registry("map_user", "service.organisation:map_user", contracts.MapUser)
ORG_USERS = _asks("org_users", "service.organisation:users", contracts.Nothing)
SHOW_PERMISSIONS = _asks("show_permissions", "service.organisation:permissions", contracts.OneJob)
APPLY_PERMISSIONS = _registry("apply_permissions", "service.organisation:apply_permissions",
                              contracts.ApplyPermissions)
RUN_WORKER = _changes("run_worker", "service.organisation:work", contracts.RunWorker, "network", "writes_vault",
                      "writes_registry", "runs_code")

# checkpoints and runs made before av watched the training
IMPORT_CHECKPOINT = _changes("import_checkpoint", "service.backfill:import_checkpoint", contracts.ImportCheckpoint,
                             "writes_vault")
IMPORT_RUN = _changes("import_run", "service.backfill:import_run", contracts.ImportRun, "network", "writes_files",
                      "writes_vault")

AREA = Area(
    name="integrations",
    edition="lite",
    routes="server.routes:router",
    commands=(
        Command("bridge", "bridge", module="command.bridge"),
        Command("connection", "connection", module="command.connection"),
        Command("import-lightning", "import_lightning", module="command.imports"),
        Command("import-mlflow", "import_mlflow", module="command.imports"),
        Command("import-pytorch", "import_pytorch", module="command.imports"),
        Command("import-transformers", "import_transformers", module="command.imports"),
        Command("migrate", "migrate", module="command.migrate",
                main_only=("export", "import", "org", "worker")),  # the new-machine transfer and organisation jobs
        Command("plugin", "plugin", module="command.plugin"),
        Command("webhooks", "webhooks", edition="main", module="command.webhooks"),
    ),
    operations=(
        ADD_CONNECTION, LIST_CONNECTIONS, SHOW_CONNECTION, TEST_CONNECTION, REMOVE_CONNECTION, IMPORT_LOGINS,
        SETUP_BRIDGE, SERVE_BRIDGE, BRIDGE_STATUS, REMOVE_BRIDGE, LFS_AGENT,
        SEARCH_PLUGINS, PLUGIN_INFO, LOCK_PLUGINS, INSTALL_PLUGINS, UPDATE_PLUGINS, REMOVE_PLUGIN, ENABLE_PLUGIN,
        DISABLE_PLUGIN, ROLLBACK_PLUGIN, VERIFY_PLUGINS, CHECK_PLUGINS, NEW_PLUGIN, TEST_PLUGIN, PLUGIN_DOCS,
        ADD_WEBHOOK, LIST_WEBHOOKS, REMOVE_WEBHOOK, PING_WEBHOOK, ENABLE_WEBHOOK, SHOW_WEBHOOK, LIST_DELIVERIES,
        PURGE_DELIVERIES, REPLAY_DELIVERY,
        LIST_SOURCES, DISCOVER_FOLDER, SCAN_COMPUTER, INSPECT_SOURCE, WRITE_OUT,
        PLAN_OPTIONS, MAKE_PLAN, WRITE_PLAN, READ_PLAN, PLAN_VIEWS, PREPARE_MIGRATION, RUN_MIGRATION, RUN_SEVERAL,
        PENDING_STEPS, UNFINISHED_MIGRATION, WRITE_PACKAGE, PUSH_MIGRATED, MIGRATION_STATUS, SYNC_ROUNDS,
        PAUSE_MIGRATION, CANCEL_MIGRATION, ROLLBACK_MIGRATION, MIGRATION_REPORT, HYDRATE, SYNC_MIGRATION, CUTOVER,
        SUGGEST_SETUP, APPLY_SUGGESTIONS,
        CHECK_REFERENCES, CHECK_MIGRATION, READ_CERTIFICATE, VERIFY_CERTIFICATE, EXPORT_CERTIFICATE, EXPORT_TRANSFER,
        IMPORT_TRANSFER, CHECK_TRANSFER,
        SHARE_CONNECTION, ORG_CONNECTIONS, REMOVE_ORG_CONNECTION, DISCOVER_ORG, CREATE_BATCH, LIST_BATCHES, SHOW_BATCH,
        SCHEDULE_BATCH, ADD_JOB, LIST_JOBS, SHOW_JOB, JOB_REPORT, JOB_TO_APPROVE, APPROVE_JOB, MOVE_JOB, ASSIGN_JOB,
        ORG_SUMMARY, ORG_CERTIFICATES, ORG_CERTIFICATE, ORG_DRY_RUN, MAP_USER, ORG_USERS, SHOW_PERMISSIONS,
        APPLY_PERMISSIONS, RUN_WORKER, IMPORT_CHECKPOINT, IMPORT_RUN,
    ),
)
