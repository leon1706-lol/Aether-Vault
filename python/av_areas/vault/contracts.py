"""What each vault operation takes. Named tuples, because the daily commands import this module and 38 data classes took
9 ms to define, named tuples 1 ms."""
from __future__ import annotations

from pathlib import Path
from typing import NamedTuple


class Nothing(NamedTuple):
    pass


class Rev(NamedTuple):
    rev: str = "HEAD"


class Revert(NamedTuple):
    rev: str
    message: str | None = None
    no_commit: bool = False
    mainline: int | None = None


class Reset(NamedTuple):
    rev: str
    mode: str = "mixed"  # soft | mixed | hard
    yes: bool = False


class Reflog(NamedTuple):
    ref: str = "HEAD"
    limit: int = 30


class ListFiles(NamedTuple):
    only: str | None = None  # staged | modified | deleted | others | ignored


class ListTree(NamedTuple):
    rev: str = "HEAD"
    path: str = ""
    recursive: bool = False


class CreateTag(NamedTuple):
    name: str
    rev: str = "HEAD"
    message: str | None = None
    force: bool = False


class ListTags(NamedTuple):
    pattern: str = "*"


class OneName(NamedTuple):
    name: str


class AddRemote(NamedTuple):
    name: str
    url: str


class RenameRemote(NamedTuple):
    old: str
    new: str


class SetRemoteUrl(NamedTuple):
    name: str
    url: str
    allow_insecure_auth: bool = False


class CheckVault(NamedTuple):
    quick: bool = False


class CollectLocal(NamedTuple):
    grace_seconds: float
    dry_run: bool = False


class Recompress(NamedTuple):
    decompress: bool = False


class Diff(NamedTuple):
    old: str | None = None
    new: str | None = None
    paths: tuple = ()
    staged: bool = False
    working: bool = False
    content: bool = False
    rtol: float = 1e-6
    atol: float = 0.0
    device: str | None = None  # None: the active profile's
    max_arrays: int = 50


class Add(NamedTuple):
    paths: tuple
    threads: int | None = None


class Remove(NamedTuple):
    paths: tuple
    cached: bool = False
    force: bool = False


class Unstage(NamedTuple):
    paths: tuple = ()


class ChangeSettings(NamedTuple):
    lfs_threshold_mb: int | None = None
    remote_url: str | None = None
    project_name: str | None = None
    compression: str | None = None
    author: str | None = None
    blocklists: str | None = None


class WriteTemplates(NamedTuple):
    avignore: bool = False
    avattributes: bool = False


class Commit(NamedTuple):
    message: str
    tags: tuple = ()
    metrics: tuple = ()  # "key=value" texts
    no_upload: bool = False
    sharpe: float | None = None
    drawdown: float | None = None
    stage_all: bool = False
    values: dict | None = None  # metrics a program already has as numbers


class DeleteBranch(NamedTuple):
    name: str
    force: bool = False


class Checkout(NamedTuple):
    target: str
    force: bool = False


class NewBranch(NamedTuple):
    name: str
    start: str | None = None
    force: bool = False


class Restore(NamedTuple):
    source: str
    paths: tuple
    force: bool = False


class Log(NamedTuple):
    limit: int = 30
    branch: str | None = None
    show_all: bool = False


class StashPush(NamedTuple):
    message: str | None = None
    include_untracked: bool = False


class StashApply(NamedTuple):
    stash_id: str | None = None
    delete_after: bool = False
    force: bool = False


class StashDrop(NamedTuple):
    stash_id: str | None = None


class Push(NamedTuple):
    remote: str | None = None
    all_tags: bool = False


class Clone(NamedTuple):
    project: str
    directory: str | None = None
    remote_url: str | None = None
    token: str | None = None
    remote_name: str = "origin"
    compress: bool | None = None


class Pull(NamedTuple):
    force: bool = False
    remote: str | None = None


class Merge(NamedTuple):
    target: str | None
    message: str | None = None
    ours: bool = False
    theirs: bool = False
    no_ff: bool = False
    force: bool = False
    report_path: str | None = None
    markers: bool = False


class MergeStep(NamedTuple):
    target: str | None = None
    message: str | None = None
    resolve_path: str | None = None
    continue_merge: bool = False
    abort_merge: bool = False
    ours: bool = False
    theirs: bool = False
    force: bool = False
    markers: bool = False


class Fetch(NamedTuple):
    paths: tuple = ()
    layers: tuple = ()
    remote: str | None = None
    fetch_all: bool = False


class InitRepository(NamedTuple):
    root: Path
    login_mode: str = "local"
    compress: bool | None = None
