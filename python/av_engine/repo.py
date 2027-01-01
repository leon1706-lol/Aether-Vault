"""One repository on disk: finding it, its configuration, its local commit registry and its remotes."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

from av_engine import editions
from av_engine import repoformat, transport
from av_engine.index import Index
from .exceptions import NoRemoteError, RemoteError
from .fsutil import atomic_write_json, atomic_write_text, make_private


def find_repo_root() -> Path | None:
    cwd = Path.cwd().resolve()
    for parent in [cwd] + list(cwd.parents):
        if (parent / ".av").is_dir():
            return parent
    return None


def configured_remote(cfg: dict) -> str | None:
    """The repository's remote, or None: a repository without one is a normal, local-only state."""
    return cfg.get("remote_url") or None


def require_remote(cfg: dict) -> str:
    url = configured_remote(cfg)
    if url is None:
        raise NoRemoteError("This repository has no remote. Add one with `av remote add origin URL`.")
    return url


# V1.6.0: a single `av commit`/`av add` invocation calls load_config() 2-3 times (once
# directly, once inside resolve_threads(), once inside commit_staged(), ...) -- each a full
# file open + json.loads() of the same unchanged bytes. Keyed by the resolved config path,
# validated against (mtime_ns, size) on every call (the same cheap heuristic
# compare_meta_safe already uses for staging change-detection) so an external edit (a
# second `av` process, a hand-edited config, the daemon's own save_config() call) is always
# seen fresh, never trusted stale -- consistent with the daemon's "no write-back cache,
# state re-validated on every request" invariant (architecture.md's Daemon Contract): this
# cache re-validates via stat on every single call, it just skips the parse when unchanged.
# Every return is a deepcopy, never the cached dict itself -- a caller doing
# `cfg = load_config(...); cfg["x"] = "y"` (common; not every call site immediately
# save_config()s afterward) must never corrupt what a later, unrelated load_config() call
# for the same repo sees.
_config_cache: dict[str, tuple[int, int, dict]] = {}


def _opted_in(cfg: dict) -> dict:
    """Registers the remotes this config lets receive credentials over plain http."""
    transport.allow_from_config(cfg)
    return cfg


def current_improver_id(repo_root: Path) -> str | None:
    """The locally active improver version (`.av/improver/current`), or None if none is set yet."""
    path = repo_root / ".av" / "improver" / "current"
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8").strip() or None


def load_config(repo_root: Path) -> dict:
    config_path = repo_root / ".av" / "config"
    if config_path.exists():
        try:
            st = config_path.stat()
            if st.st_mode & 0o077 and os.name != "nt":
                make_private(config_path)  # written by an older av; it may hold the registry token
                st = config_path.stat()
            cache_key = str(config_path)
            cached = _config_cache.get(cache_key)
            if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                return _opted_in(copy.deepcopy(cached[2]))
            with open(config_path, "r") as f:
                cfg = json.load(f)
            # Repos initialized before per-project separation was added have no
            # project_id/project_name. Backfill once and persist immediately — generating a
            # fresh uuid4 on every load_config() call without saving it would give the same
            # repo a different identity on each command invocation (every push would look
            # like a new project).
            if "project_id" not in cfg or "project_name" not in cfg:
                import uuid  # V1.6.0 (WS2.1): one-time backfill branch only -- the common
                              # case (an already-migrated repo's config) never pays for this.
                cfg.setdefault("project_id", uuid.uuid4().hex)
                cfg.setdefault("project_name", repo_root.name)
                save_config(repo_root, cfg)  # also refreshes the cache entry, see below
                return copy.deepcopy(cfg)
            _config_cache[cache_key] = (st.st_mtime_ns, st.st_size, copy.deepcopy(cfg))
            return _opted_in(cfg)
        except (json.JSONDecodeError, OSError) as exc:
            print(f"Warning: Failed to load config, using defaults: {exc}", file=sys.stderr)
    import uuid  # V1.6.0 (WS2.1): only reached when .av/config doesn't exist yet (no repo
                  # to speak of) or failed to parse -- never on a normal status/add call.
    return {
        "lfs_threshold_mb": 50,
        "remote_url": "http://localhost:8000",
        "project_id": uuid.uuid4().hex,
        "project_name": repo_root.name,
    }


def save_config(repo_root: Path, config: dict) -> None:
    config_path = repo_root / ".av" / "config"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(config_path, json.dumps(config, indent=2), private=True)
    # Refresh the cache with exactly what was just written, so a load_config() call right
    # after a save_config() call (a very common pattern: `cfg = load_config(...);
    # cfg["x"] = y; save_config(repo_root, cfg)`) sees the new value immediately rather than
    # only on the NEXT call once the stat check notices the file changed. On any stat
    # failure, drop the entry rather than risk it going stale -- the next load_config() then
    # just re-reads from disk, the safe default.
    try:
        st = config_path.stat()
        _config_cache[str(config_path)] = (st.st_mtime_ns, st.st_size, copy.deepcopy(config))
    except OSError:
        _config_cache.pop(str(config_path), None)


def commit_author(cfg: dict) -> str:
    """AV_AUTHOR, else the name set with `av config --author`, else "anonymous"."""
    return os.environ.get("AV_AUTHOR") or cfg.get("author") or "anonymous"


def load_registry(repo_root: Path) -> dict:
    """Load the local metadata registry (.av/registry.json)."""
    reg_path = repo_root / ".av" / "registry.json"
    if reg_path.exists():
        try:
            with open(reg_path, "r") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {"tags": [], "metrics": []}


def update_registry(repo_root: Path, tags: list[str], metrics: dict) -> None:
    """Merge new tags and metric keys into the local registry.

    A no-op commit (no new tag/metric names) skips the write+fsync entirely -- this ran
    unconditionally on every single commit before, for a set that usually never changes.
    """
    reg = load_registry(repo_root)
    new_tags = sorted(set(reg["tags"]) | set(tags))
    new_metrics = sorted(set(reg["metrics"]) | set(metrics.keys()))
    if new_tags == reg["tags"] and new_metrics == reg["metrics"]:
        return
    reg["tags"] = new_tags
    reg["metrics"] = new_metrics
    atomic_write_json(repo_root / ".av" / "registry.json", reg)


ORIGIN = "origin"


def _init_repo_structure(repo_root: Path, extra_config: dict | None = None) -> None:
    """Bootstrap the .av/ directory layout. `extra_config` joins the first config write: each write costs an fsync."""
    import uuid  # V1.6.0 (WS2.1): `av init`-only -- never worth core.py's own module scope.
    av_dir = repo_root / ".av"
    (av_dir / "objects").mkdir(parents=True, exist_ok=True)
    (av_dir / "refs" / "heads").mkdir(parents=True, exist_ok=True)
    (av_dir / "commits").mkdir(parents=True, exist_ok=True)

    save_config(repo_root, {
        "format": repoformat.REPO_FORMAT,
        "lfs_threshold_mb": 50,
        # AV Lite starts without a registry; `av remote add origin URL` adds one.
        **({} if editions.is_lite() and not (extra_config or {}).get("remote_url") else {"remote_url": "http://localhost:8000"}),
        "project_id": uuid.uuid4().hex,
        "project_name": repo_root.name,
        **(extra_config or {}),
    })

    idx = Index(repo_root)
    idx.save()

    with open(av_dir / "HEAD", "w") as f:
        f.write("ref: refs/heads/main\n")

    with open(av_dir / "refs" / "heads" / "main", "w") as f:
        f.write("")


def resolve_remote(repo_root: Path, cfg: dict | None = None, remote: str | None = None) -> tuple[str, str | None]:
    """THE shared `(remote_url, api_token)` resolution, used across every call site that
    needs a client. A live `av login` session takes priority over `cfg["remote_api_token"]`
    but ONLY when issued for the SAME registry this repo points at -- a session from a
    different server is silently ignored, never sent cross-server. `remote` names an entry
    of `cfg["remotes"]` (`av remote`); None/"origin" is the repo's own `remote_url`."""
    cfg = cfg if cfg is not None else load_config(repo_root)
    remote_url = cfg.get("remote_url") or ""
    if remote and remote != ORIGIN:
        entry = (cfg.get("remotes") or {}).get(remote)
        if not entry or not entry.get("url"):
            raise RemoteError(f"no remote named '{remote}': see `av remote list`")
        remote_url = entry["url"]
        token = entry.get("token")
    else:
        token = cfg.get("remote_api_token")

    from av_engine import session_store

    env_token = os.environ.get("AV_ACCESS_TOKEN")
    if env_token and os.environ.get("AV_ACCESS_TOKEN_URL", "").rstrip("/") == remote_url.rstrip("/"):
        return remote_url, env_token

    from av_engine import accounts_store

    if accounts_store.exists():
        bound = entry.get("account") if remote and remote != ORIGIN else None
        found = accounts_store.credential_for(remote_url, bound or cfg.get("account"))
        if found:
            return remote_url, found

    session = session_store.load_session()
    if session and session.get("url") == remote_url and session.get("token"):
        return remote_url, session["token"]

    return remote_url, token
