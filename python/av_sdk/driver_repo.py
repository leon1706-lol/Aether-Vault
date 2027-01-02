"""Opening the repository a Driver command names: a local folder, `remote://NAME` or `remote://REMOTE/NAME`.

Lives with the SDK, because it needs the credential and remote resolution the Driver is not allowed to import."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def remote_spec(spec: str, repo_root: Path | None = None) -> dict[str, Any] | None:
    """For `remote://[REMOTE/]NAME`: where the runtime should connect and with which credential; None for a local folder."""
    if not spec.startswith("remote://"):
        return None
    from av_sdk import storage

    from av_engine.repo import find_repo_root, resolve_remote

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
    from av_engine.repo import find_repo_root, resolve_remote

    rest = spec[len("remote://"):]
    remote, _, name = rest.rpartition("/")
    if not name:
        raise storage.StorageError("validation", f"'{spec}' names no project: use remote://NAME or remote://REMOTE/NAME", "bad_remote")
    root = repo_root or find_repo_root()
    if root is None:
        raise storage.StorageError("validation", "a remote:// repository is found through the remotes of the repository you are in: run this inside one", "no_repository")
    url, token = resolve_remote(root, None, remote or None)
    if not url:
        raise storage.StorageError("validation", "this repository has no remote: see `av remote add`", "no_remote")
    repository = storage.open_remote(url, name, token)
    return repository, storage.reader_scope(url, repository.project_id, token)


def with_profile(name: str, spec: dict[str, Any], options: dict[str, Any], mode_given: bool) -> dict[str, Any]:
    """`options` of a mount under the registry profile `name`: its project, one of its refs, its mode, and no more than its limits."""
    from av_driver.core.workloads import amount
    from av_driver.rules import policy
    from av_sdk import storage

    repository = storage.open_remote(spec["url"], spec["project"], spec.get("token"))
    found = next((row for row in repository.driver_profiles() if row.get("name") == name), None)
    if found is None:
        raise storage.StorageError("validation", f"the registry has no profile named {name}", "no_profile")
    if found["project_id"] != repository.project_id:
        raise storage.StorageError("validation", f"the profile {name} is for another project", "wrong_project")
    out = dict(options)
    out["ref"] = options.get("ref") or found["refs"][0]
    if out["ref"] not in found["refs"]:
        raise storage.StorageError("validation", f"the profile {name} allows only: {', '.join(found['refs'])}", "ref_not_allowed")
    if mode_given and options.get("mode") not in ("read-only", found["mode"]):
        raise storage.StorageError("validation", f"the profile {name} mounts {found['mode']}", "mode_not_allowed")
    if not mode_given:
        out["mode"] = found["mode"]
    limits = found.get("limits") or {}
    for option, key, unit in (("cache_limit", "cache_gb", 2**30), ("bandwidth", "bandwidth_mbps", 125_000)):
        ceiling = None if limits.get(key) is None else int(float(limits[key]) * unit)
        own = amount(options[option], f"--{option.replace('_', '-')}") if options.get(option) else None
        out[option] = policy.limit(own, ceiling)
    return out
