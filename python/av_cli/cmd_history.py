"""The 1.16 name of the history commands (`commit`, `branch`, `checkout`, `switch`, `restore`, `log`, `stash`,
`list-meta`, `push`); they live in the area `vault`."""
from av_areas.vault.command.commit import commit
from av_areas.vault.command.log import list_meta, log
from av_areas.vault.command.publish import push
from av_areas.vault.command.stash import stash, stash_apply_cmd, stash_drop_cmd, stash_list_cmd, stash_pop_cmd, stash_push_cmd
from av_areas.vault.command.switching import branch, checkout, restore, switch

__all__ = ["branch", "checkout", "commit", "list_meta", "log", "push", "restore", "stash", "stash_apply_cmd",
           "stash_drop_cmd", "stash_list_cmd", "stash_pop_cmd", "stash_push_cmd", "switch"]
