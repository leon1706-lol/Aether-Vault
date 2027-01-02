"""What the vault area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"vault.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"vault.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


SHOW_COMMIT = _reads("show_commit", "service.history_view:show", contracts.Rev)
REFLOG = _reads("reflog", "service.history_view:reflog", contracts.Reflog)
LIST_FILES = _reads("list_files", "service.history_view:list_files", contracts.ListFiles)
LIST_TREE = _reads("list_tree", "service.history_view:list_tree", contracts.ListTree)
REVERT = _changes("revert", "service.rewind:revert", contracts.Revert, "network", "writes_vault", "writes_files",
                  repeatable=False)
RESET = _changes("reset", "service.rewind:reset", contracts.Reset, "network", "writes_vault", "writes_files")
CREATE_TAG = _changes("create_tag", "service.tags:create", contracts.CreateTag, "network", "writes_vault",
                      "writes_registry")
LIST_TAGS = _reads("list_tags", "service.tags:listing", contracts.ListTags)
SHOW_TAG = _reads("show_tag", "service.tags:show", contracts.OneName)
DELETE_TAG = _changes("delete_tag", "service.tags:delete", contracts.OneName, "network", "writes_vault",
                      "writes_registry", "deletes", repeatable=False)
LIST_REMOTES = _reads("list_remotes", "service.remotes:listing", contracts.Nothing)
SHOW_REMOTE = _reads("show_remote", "service.remotes:show", contracts.OneName, "network")
ADD_REMOTE = _changes("add_remote", "service.remotes:add", contracts.AddRemote, "writes_files", repeatable=False)
REMOVE_REMOTE = _changes("remove_remote", "service.remotes:remove", contracts.OneName, "writes_files", repeatable=False)
RENAME_REMOTE = _changes("rename_remote", "service.remotes:rename", contracts.RenameRemote, "writes_files",
                         repeatable=False)
SET_REMOTE_URL = _changes("set_remote_url", "service.remotes:set_url", contracts.SetRemoteUrl, "writes_files")
CHECK_VAULT = _reads("check_vault", "service.upkeep:check", contracts.CheckVault)
COLLECT_LOCAL = _changes("collect_local", "service.upkeep:collect_local", contracts.CollectLocal, "writes_vault",
                         "deletes")
RECOMPRESS = _changes("recompress", "service.upkeep:recompress", contracts.Recompress, "writes_vault")
COLLECT_REGISTRY = _changes("collect_registry", "service.upkeep:collect_registry", contracts.Nothing, "network",
                            "writes_registry", "deletes")
DIFF = _reads("diff", "service.compare:compare", contracts.Diff)
ADD = _changes("add", "service.staging:add", contracts.Add, "writes_vault")
REMOVE = _changes("remove", "service.staging:remove", contracts.Remove, "writes_vault", "writes_files", "deletes",
                  repeatable=False)
UNSTAGE = _changes("unstage", "service.staging:unstage", contracts.Unstage, "writes_vault")
STATUS = _reads("status", "service.staging:status", contracts.Nothing)
SHOW_SETTINGS = _reads("show_settings", "service.settings:show", contracts.Nothing)
CHANGE_SETTINGS = _changes("change_settings", "service.settings:change", contracts.ChangeSettings, "network",
                           "writes_files")
WRITE_TEMPLATES = _changes("write_templates", "service.settings:write_templates", contracts.WriteTemplates,
                           "writes_files")

AREA = Area(
    name="vault",
    edition="lite",
    commands=(
        Command("add", "add", module="command.staging"),
        Command("config", "config", module="command.config"),
        Command("file", "file", module="command.config"),
        Command("rm", "rm", module="command.staging"),
        Command("status", "status", module="command.staging"),
        Command("unstage", "unstage", module="command.staging"),
        Command("diff", "diff", module="command.diff"),
        Command("fsck", "fsck", module="command.fsck"),
        Command("gc", "gc", module="command.gc"),
        Command("ls-files", "ls_files", module="command.rev"),
        Command("ls-tree", "ls_tree", module="command.rev"),
        Command("reflog", "reflog", module="command.rev"),
        Command("remote", "remote", module="command.remote"),
        Command("reset", "reset", module="command.rev"),
        Command("revert", "revert", module="command.rev"),
        Command("show", "show", module="command.rev"),
        Command("tag", "tag", module="command.tag"),
    ),
    operations=(
        SHOW_COMMIT, REFLOG, LIST_FILES, LIST_TREE, REVERT, RESET, CREATE_TAG, LIST_TAGS, SHOW_TAG, DELETE_TAG,
        LIST_REMOTES, SHOW_REMOTE, ADD_REMOTE, REMOVE_REMOTE, RENAME_REMOTE, SET_REMOTE_URL, CHECK_VAULT,
        COLLECT_LOCAL, RECOMPRESS, COLLECT_REGISTRY, DIFF, ADD,
        REMOVE, UNSTAGE, STATUS, SHOW_SETTINGS, CHANGE_SETTINGS, WRITE_TEMPLATES,
    ),
)
