"""What the governance area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"governance.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"governance.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


def _asks(verb: str, run: str, takes: type) -> Operation:
    return _reads(verb, run, takes, "network")


def _registry(verb: str, run: str, takes: type, *more: str, **rest) -> Operation:
    return _changes(verb, run, takes, "network", "writes_registry", *more, **rest)


LIST_AUDIT = _asks("list_audit", "service.audit:listing", contracts.ListAudit)
EXPORT_AUDIT = _changes("export_audit", "service.audit:export", contracts.ExportAudit, "network", "writes_files")
VERIFY_AUDIT = _asks("verify_audit", "service.audit:verify", contracts.VerifyAudit)
ANCHOR_AUDIT = _changes("anchor_audit", "service.audit:anchor", contracts.AnchorAudit, "network", "writes_files")
PRUNE_AUDIT = _registry("prune_audit", "service.audit:prune", contracts.PruneAudit, "deletes", repeatable=False)
EXPORT_PACK = _changes("export_pack", "service.pack:export", contracts.ExportPack, "network", "writes_files")
VERIFY_PACK = _reads("verify_pack", "service.pack:verify", contracts.VerifyPack)
SET_HOLD = _registry("set_hold", "service.holds:set_hold", contracts.SetHold, repeatable=False)
LIST_HOLDS = _asks("list_holds", "service.holds:holds", contracts.ListHolds)
SHOW_HOLD = _asks("show_hold", "service.holds:show", contracts.OneProject)
RELEASE_HOLD = _registry("release_hold", "service.holds:release", contracts.SetHold, repeatable=False)
DELETE_PROJECT = _registry("delete_project", "service.holds:delete_project", contracts.OneProject, "deletes",
                           repeatable=False)
LIST_TRASH = _asks("list_trash", "service.holds:trash_items", contracts.Nothing)
RESTORE_ITEM = _registry("restore_item", "service.holds:restore", contracts.OneItem, repeatable=False)
EMPTY_TRASH = _registry("empty_trash", "service.holds:empty", contracts.Nothing, "deletes")
CREATE_BACKUP = _changes("create_backup", "server.service.backup:create", contracts.CreateBackup, "network",
                         "writes_files", "runs_code")
VERIFY_BACKUP = _reads("verify_backup", "server.service.backup:verify", contracts.VerifyBackup)
RESTORE_BACKUP = _registry("restore_backup", "server.service.backup:restore", contracts.RestoreBackup,
                           "writes_files", "runs_code", "deletes", repeatable=False)
SEAL_ENV = _changes("seal_env", "service.secrets:seal", contracts.SealEnv, "writes_files", "deletes")
UNSEAL_ENV = _changes("unseal_env", "service.secrets:unseal", contracts.UnsealEnv, "writes_files")
SECRETS_STATE = _reads("secrets_state", "service.secrets:state", contracts.SecretsState)
EXPORT_ARCHIVE = _changes("export_archive", "service.archive:export", contracts.ExportArchive, "network",
                          "writes_files")
RESTORE_ARCHIVE = _registry("restore_archive", "service.archive:restore", contracts.RestoreArchive, "writes_files")
KEYGEN = _changes("keygen", "service.signing:keygen", contracts.Nothing, "writes_vault", repeatable=False)
LIST_KEYS = _reads("list_keys", "service.signing:listing", contracts.Nothing)
KEY_FINGERPRINT = _reads("key_fingerprint", "service.signing:fingerprint", contracts.Nothing)
ROTATE_KEY = _changes("rotate_key", "service.signing:rotate", contracts.Nothing, "writes_vault", repeatable=False)
EXPORT_SIGNATURE = _changes("export_signature", "service.signing:export_signature", contracts.ExportSignature,
                            "writes_files")
ATTEST = _changes("attest", "service.signing:attest", contracts.OneCommit, "writes_vault", repeatable=False)
VERIFY_COMMIT = _reads("verify_commit", "service.signing:verify", contracts.VerifyCommit)
ADD_COMMENT = _registry("add_comment", "service.collab:add_comment", contracts.AddComment, repeatable=False)
LIST_COMMENTS = _asks("list_comments", "service.collab:comments", contracts.ListComments)
RESOLVE_COMMENT = _registry("resolve_comment", "service.collab:resolve_comment", contracts.OneComment)
COMMENT_FEED = _asks("comment_feed", "service.collab:feed", contracts.CommentFeed)
ADD_ALERT = _registry("add_alert", "service.collab:add_alert", contracts.AddAlert, repeatable=False)
LIST_ALERTS = _asks("list_alerts", "service.collab:alert_rules", contracts.Nothing)
REMOVE_ALERT = _registry("remove_alert", "service.collab:remove_alert", contracts.OneAlert, "deletes", repeatable=False)
TEST_ALERT = _registry("test_alert", "service.collab:test_alert", contracts.OneAlert, repeatable=False)
PUBLISH_PAGE = _registry("publish_page", "service.collab:publish_page", contracts.Nothing)
LIST_PAGES = _asks("list_pages", "service.collab:pages", contracts.Nothing)
WITHDRAW_PAGE = _registry("withdraw_page", "service.collab:withdraw_page", contracts.Nothing, repeatable=False)

AREA = Area(
    name="governance",
    edition="main",
    routes="server.routes:router",
    commands=(
        Command("admin", "admin", module="command.admin"),
        Command("alerts", "alerts", module="command.alerts"),
        Command("audit", "audit", module="command.audit"),
        Command("comment", "comment", module="command.comment"),
        Command("compliance", "compliance", module="command.compliance"),
        Command("hold", "hold", module="command.hold"),
        Command("page", "page", module="command.page"),
        Command("project", "project", module="command.trash"),
        Command("registry", "registry", module="command.registry"),
        Command("secrets", "secrets", module="command.secrets"),
        Command("trash", "trash", module="command.trash"),
        Command("verify", "verify", edition="lite", module="command.registry"),  # every edition checks signatures
    ),
    operations=(LIST_AUDIT, EXPORT_AUDIT, VERIFY_AUDIT, ANCHOR_AUDIT, PRUNE_AUDIT, EXPORT_PACK, VERIFY_PACK,
                SET_HOLD, LIST_HOLDS, SHOW_HOLD, RELEASE_HOLD, DELETE_PROJECT, LIST_TRASH, RESTORE_ITEM, EMPTY_TRASH,
                CREATE_BACKUP, VERIFY_BACKUP, RESTORE_BACKUP, SEAL_ENV, UNSEAL_ENV, SECRETS_STATE, EXPORT_ARCHIVE,
                RESTORE_ARCHIVE, KEYGEN, LIST_KEYS, KEY_FINGERPRINT, ROTATE_KEY, EXPORT_SIGNATURE, ATTEST,
                VERIFY_COMMIT, ADD_COMMENT, LIST_COMMENTS, RESOLVE_COMMENT, COMMENT_FEED, ADD_ALERT, LIST_ALERTS,
                REMOVE_ALERT, TEST_ALERT, PUBLISH_PAGE, LIST_PAGES, WITHDRAW_PAGE),
)
