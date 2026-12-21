"""Opening the repository a Driver command names: a local folder, `remote://NAME` or `remote://REMOTE/NAME`.

Lives in av_cli because it needs the credential and remote resolution the Driver is not allowed to import."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any


def remote_spec(spec: str, repo_root: Path | None = None) -> dict[str, Any] | None:
    """For `remote://[REMOTE/]NAME`: where the runtime should connect and with which credential; None for a local folder."""
    if not spec.startswith("remote://"):
        return None
    from av_sdk import storage

    from .core import find_repo_root, resolve_remote

    root = repo_root or find_repo_root()
    if root is None:
        raise storage.StorageError("validation", "a remote:// repository is found through the remotes of the repository you are in: run this inside one", "no_repository")
    remote, _, name = spec[len("remote://"):].rpartition("/")
    if not name:
        raise storage.StorageError("validation", f"'{spec}' names no project: use remote://NAME or remote://REMOTE/NAME", "bad_remote")
    url, token = resolve_remote(root, None, remote or None)
    if not url:
        raise storage.StorageError("validation", "this repository has no remote: see `av remote add`", "no_remote")
    return {"kind": "remote", "url": url, "project": name, "token": token}


def open_spec(spec: str, repo_root: Path | None = None) -> tuple[Any, str]:
    """(repository, scope). The scope names who is reading: the same folder, or the same registry, project and credential, so
    the cache never hands one scope's data to another without that scope's own proof."""
    from av_sdk import storage

    if not spec.startswith("remote://"):
        repo = storage.open_repository(spec)
        return repo, f"local:{repo.root}"
    from .core import find_repo_root, resolve_remote

    rest = spec[len("remote://"):]
    remote, _, name = rest.rpartition("/")
    if not name:
        raise storage.StorageError("validation", f"'{spec}' names no project: use remote://NAME or remote://REMOTE/NAME", "bad_remote")
    root = repo_root or find_repo_root()
    url, token = resolve_remote(root, None, remote or None)
    if not url:
        raise storage.StorageError("validation", "this repository has no remote: see `av remote add`", "no_remote")
    repository = storage.open_remote(url, name, token)
    who = hashlib.sha256(f"{url}|{repository.project_id}|{token or ''}".encode()).hexdigest()[:24]
    return repository, f"remote:{who}"
