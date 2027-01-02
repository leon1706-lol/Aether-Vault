"""What each vault operation takes."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Nothing:
    pass


@dataclass(frozen=True)
class Rev:
    rev: str = "HEAD"


@dataclass(frozen=True)
class Revert:
    rev: str
    message: str | None = None
    no_commit: bool = False
    mainline: int | None = None


@dataclass(frozen=True)
class Reset:
    rev: str
    mode: str = "mixed"  # soft | mixed | hard
    yes: bool = False


@dataclass(frozen=True)
class Reflog:
    ref: str = "HEAD"
    limit: int = 30


@dataclass(frozen=True)
class ListFiles:
    only: str | None = None  # staged | modified | deleted | others | ignored


@dataclass(frozen=True)
class ListTree:
    rev: str = "HEAD"
    path: str = ""
    recursive: bool = False


@dataclass(frozen=True)
class CreateTag:
    name: str
    rev: str = "HEAD"
    message: str | None = None
    force: bool = False


@dataclass(frozen=True)
class ListTags:
    pattern: str = "*"


@dataclass(frozen=True)
class OneName:
    name: str


@dataclass(frozen=True)
class AddRemote:
    name: str
    url: str


@dataclass(frozen=True)
class RenameRemote:
    old: str
    new: str


@dataclass(frozen=True)
class SetRemoteUrl:
    name: str
    url: str
    allow_insecure_auth: bool = False


@dataclass(frozen=True)
class CheckVault:
    quick: bool = False


@dataclass(frozen=True)
class CollectLocal:
    grace_seconds: float
    dry_run: bool = False


@dataclass(frozen=True)
class Recompress:
    decompress: bool = False


@dataclass(frozen=True)
class Diff:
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


@dataclass(frozen=True)
class Add:
    paths: tuple
    threads: int | None = None


@dataclass(frozen=True)
class Remove:
    paths: tuple
    cached: bool = False
    force: bool = False


@dataclass(frozen=True)
class Unstage:
    paths: tuple = ()


@dataclass(frozen=True)
class ChangeSettings:
    lfs_threshold_mb: int | None = None
    remote_url: str | None = None
    project_name: str | None = None
    compression: str | None = None
    author: str | None = None
    blocklists: str | None = None


@dataclass(frozen=True)
class WriteTemplates:
    avignore: bool = False
    avattributes: bool = False
