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
COMMIT = _changes("commit", "service.commit:commit", contracts.Commit, "network", "writes_vault", "writes_registry",
                  repeatable=False)
LIST_BRANCHES = _reads("list_branches", "service.branches:listing", contracts.Nothing)
CREATE_BRANCH = _changes("create_branch", "service.branches:create", contracts.OneName, "writes_vault", repeatable=False)
DELETE_BRANCH = _changes("delete_branch", "service.branches:delete", contracts.DeleteBranch, "writes_vault", "deletes",
                         repeatable=False)
DELETE_REMOTE_BRANCH = _changes("delete_remote_branch", "service.branches:delete_remote", contracts.OneName, "network",
                                "writes_registry", "deletes", repeatable=False)
CHECKOUT = _changes("checkout", "service.switching:checkout", contracts.Checkout, "network", "writes_vault",
                    "writes_files")
SWITCH = _changes("switch", "service.switching:switch", contracts.Checkout, "network", "writes_vault", "writes_files")
NEW_BRANCH = _changes("new_branch", "service.switching:new_branch", contracts.NewBranch, "network", "writes_vault",
                      "writes_files", repeatable=False)
RESTORE = _changes("restore", "service.switching:restore", contracts.Restore, "network", "writes_files")
LOG = _reads("log", "service.log:log", contracts.Log)
LIST_META = _reads("list_meta", "service.publish:list_meta", contracts.Nothing)
STASH_PUSH = _changes("stash_push", "service.stash:push", contracts.StashPush, "network", "writes_vault",
                      "writes_files", repeatable=False)
STASH_APPLY = _changes("stash_apply", "service.stash:apply", contracts.StashApply, "network", "writes_vault",
                       "writes_files", repeatable=False)
LIST_STASHES = _reads("list_stashes", "service.stash:listing", contracts.Nothing)
DROP_STASH = _changes("drop_stash", "service.stash:drop", contracts.StashDrop, "writes_vault", "deletes",
                      repeatable=False)
PUSH = _changes("push", "service.publish:push", contracts.Push, "network", "writes_vault", "writes_registry")
CLONE = _changes("clone", "service.cloning:clone", contracts.Clone, "network", "writes_vault", "writes_files",
                 repeatable=False)
PULL = _changes("pull", "service.pulling:pull", contracts.Pull, "network", "writes_vault", "writes_files")
MERGE = _changes("merge", "service.merging:merge", contracts.Merge, "network", "writes_vault", "writes_files",
                 "writes_registry")
MERGE_STEP = _changes("merge_step", "service.merging:step", contracts.MergeStep, "network", "writes_vault",
                      "writes_files", "writes_registry", repeatable=False)
FETCH = _changes("fetch", "service.fetching:fetch", contracts.Fetch, "network", "writes_vault")
INIT = _changes("init", "service.repository:create", contracts.InitRepository, "writes_files", repeatable=False)

AREA = Area(
    name="vault",
    edition="lite",
    needs=("evaluation",),  # a merge asks the branch's policy first
    routes="server.routes:router",
    sdk="sdk:Methods",
    commands=(
        Command("init", "init", module="command.init"),
        Command("clone", "clone", module="command.clone"),
        Command("fetch", "fetch", module="command.fetch"),
        Command("merge", "merge", module="command.merge"),
        Command("pull", "pull", module="command.pull"),
        Command("branch", "branch", module="command.switching"),
        Command("checkout", "checkout", module="command.switching"),
        Command("commit", "commit", module="command.commit"),
        Command("list-meta", "list_meta", module="command.log"),
        Command("log", "log", module="command.log"),
        Command("push", "push", module="command.publish"),
        Command("restore", "restore", module="command.switching"),
        Command("stash", "stash", module="command.stash"),
        Command("switch", "switch", module="command.switching"),
        Command("add", "add", module="command.staging"),
        Command("config", "config", module="command.config"),
        Command("file", "file", module="command.config"),
        Command("rm", "rm", module="command.staging"),
        Command("status", "status", module="command.staging"),
        Command("unstage", "unstage", module="command.staging"),
        Command("diff", "diff", module="command.diff", main_options=("--content",)),
        Command("fsck", "fsck", module="command.fsck"),
        Command("gc", "gc", module="command.gc", main_options=("(no flag: remote registry garbage collection)",)),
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
        COMMIT, LIST_BRANCHES, CREATE_BRANCH, DELETE_BRANCH, DELETE_REMOTE_BRANCH, CHECKOUT, SWITCH, NEW_BRANCH,
        RESTORE, LOG, LIST_META, STASH_PUSH, STASH_APPLY, LIST_STASHES, DROP_STASH, PUSH,
        CLONE, PULL, MERGE, MERGE_STEP, FETCH, INIT,
    ),
)
