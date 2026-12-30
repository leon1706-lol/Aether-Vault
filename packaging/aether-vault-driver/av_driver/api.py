"""The public Python API of AV Driver. The CLI is a thin layer over these functions; they return plain dictionaries
with the same shape as the CLI's JSON."""
from __future__ import annotations

import os
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from av_driver.accel import direct, probe
from av_driver import driver_version
from av_driver.core import config as config_mod
from av_driver.core import autostart, ipc
from av_driver.core import explorer as explorer_mod
from av_driver.core import modules as catalogue
from av_driver.core import nativecore
from av_driver.core import runtime as runtime_mod
from av_driver.core import safemode as safemode_mod
from av_driver.core import state as state_mod
from av_driver.core.files import atomic_write_json, driver_home
from av_driver.cache import area as area_mod
from av_driver.cache import warm as warm_mod
from av_driver.fs import archives as archive_mod
from av_driver.fs.host import read_entry
from av_driver.cache.hydrate import source_of
from av_driver.compute import disk as disk_mod
from av_driver.compute import pools as pools_mod
from av_driver.compute import topology as topology_mod
from av_driver.fs import learn as learn_mod
from av_driver.fs import receipts as receipts_mod
from av_driver.fs import repair as repair_mod
from av_driver.rules import cpuplan
from av_driver.tune import select as select_mod
from av_driver.cache.memory import MemoryCache
from av_driver.cache.service import ObjectService
from av_driver.cache.store import Cache
from av_driver.errors import DriverError
from av_driver.rules import agents
from av_driver.io.engine import Engine
from av_driver.fs import mountpoint
from av_sdk import storage


def status() -> dict[str, Any]:
    """Installed, active, off; modules; limits in use. Starts nothing and talks to nothing."""
    state = state_mod.load()
    config = config_mod.load()
    out = state_mod.summary(state)
    out.update(version=driver_version(), home=str(driver_home()), profile=config["profile"],
               limits=config_mod.effective_limits(config), settings=config_mod.effective_settings(config),
               filesystem=filesystem_drivers())
    endpoint = runtime_mod.running()
    out.update(running=endpoint is not None, pid=endpoint["pid"] if endpoint else None, login_entry=autostart.is_enabled(),
               safe_mode=safemode_mod.status(), core=dict(zip(("running", "why"), nativecore.describe())))
    out["verify"] = dict(zip(("level", "chosen_by"), config_mod.repeat_check(config)))
    if (driver_home() / "saves").is_dir():
        from av_driver.accel import control

        out["saves"] = control.saves()
    return out


def filesystem_drivers() -> dict[str, bool]:
    """Which filesystem drivers exist on this machine (found, not loaded)."""
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return {"dokany": (system / "dokan2.dll").is_file() or (system / "dokan1.dll").is_file(),
                "projfs": (system / "ProjectedFSLib.dll").is_file()}
    if sys.platform == "darwin":
        return {"macfuse": Path("/usr/local/lib/libfuse.2.dylib").exists() or Path("/Library/Filesystems/macfuse.fs").exists(),
                "fuse-t": Path("/usr/local/lib/libfuse-t.dylib").exists() or Path("/Library/Filesystems/fuse-t.fs").exists()}
    return {"fuse3": _has_fuse3()}


def _has_fuse3(roots: tuple[str, ...] = ("/usr/lib", "/usr/lib64", "/lib")) -> bool:
    """libfuse 3 in the usual places, whatever its version: distributions ship `.so.3` and, since 3.17, `.so.4`."""
    return any(next(Path(root).glob(pattern), None) is not None
               for root in roots for pattern in ("libfuse3.so.*", "*-linux-gnu*/libfuse3.so.*"))


def install() -> dict[str, Any]:
    """Mark the Driver installed (inactive). Creates the folder; changes nothing else on the machine."""
    driver_home().mkdir(parents=True, exist_ok=True)
    state_mod.install()
    return status()


def uninstall(purge_cache: bool = False) -> dict[str, Any]:
    """Back to not installed. The cache stays unless `purge_cache`; the user's repositories are never touched."""
    import shutil

    runtime_mod.stop_runtime()
    autostart.remove()
    explorer_mod.remove()
    state_mod.uninstall()
    home = driver_home()
    removed = []
    for name in ("config.json", "state.json", "mounts.json", "peers.json", "agents.json", "tuning.json"):
        path = home / name
        if path.is_file():
            path.unlink()
            removed.append(name)
    if purge_cache and (home / "cache").is_dir():
        shutil.rmtree(home / "cache", ignore_errors=True)
        removed.append("cache")
    return {**status(), "removed": removed}


def enable(names: list[str] | None = None) -> dict[str, Any]:
    state_mod.enable(names)
    return status()


def disable(names: list[str] | None = None) -> dict[str, Any]:
    state_mod.disable(names)
    if not names:
        runtime_mod.stop_runtime()
    return status()


def modules() -> list[dict[str, Any]]:
    enabled = set(state_mod.load()["modules"])
    return [{"name": m.name, "title": m.title, "version": m.version, "requires": list(m.requires), "required": m.required,
             "capabilities": list(m.capabilities), "enabled": m.name in enabled}
            for m in catalogue.MODULES.values()]


def switch_off() -> dict[str, Any]:
    """Off means off: the switch is written first, so nothing can start again, then the runtime is ended."""
    state_mod.switch_off()
    runtime_mod.stop_runtime()
    autostart.remove()  # both come back with `on`
    explorer_mod.remove(forget=False)
    return status()


def start() -> dict[str, Any]:
    """Start the runtime now (it also starts by itself when something needs it)."""
    runtime_mod.ensure_runtime()
    return status()


def stop() -> dict[str, Any]:
    """End the runtime. Nothing in the repository or the cache changes."""
    stopped = runtime_mod.stop_runtime()
    return {**status(), "was_running": stopped}


def restart() -> dict[str, Any]:
    runtime_mod.stop_runtime()
    return start()


def runtime_info() -> dict[str, Any]:
    """Ask the running runtime about itself (needs it to run)."""
    from av_driver.core import ipc

    with ipc.Client() as client:
        return dict(client.call("info"))


def logs(lines: int = 50) -> list[str]:
    path = runtime_mod.log_path()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-max(1, lines):]


def switch_on() -> dict[str, Any]:
    state_mod.switch_on()
    if config_mod.effective_settings(config_mod.load()).get("start_at_login"):
        autostart.enable()
    explorer_mod.restore()
    return status()


def explorer(action: str) -> dict[str, Any]:
    """The file manager's menu entries: `install` or `remove`. Opt-in."""
    if action == "install":
        return {"installed": True, "entries": explorer_mod.install()}
    return {"installed": False, "removed": explorer_mod.remove()}


def configure(profile: str | None = None, sets: dict[str, str] | None = None) -> dict[str, Any]:
    config = config_mod.configure(profile=profile, sets=sets)
    if sets and "start_at_login" in sets:
        if config["settings"].get("start_at_login"):
            autostart.enable()
        else:
            autostart.remove()
    return status()


def capabilities(edition: str = "lite", repository_ok: bool | None = None, remote: dict[str, Any] | None = None) -> dict[str, Any]:
    """What can be done here, by layer: the Driver itself, the edition, the repository, the remote. `remote` is the registry's
    `/api/health` `driver` block (or None for a local-only repository, or {} for a registry that does not publish one). The
    effective level is the proven minimum over the layers that apply."""
    from av_driver.rules import capability

    state = state_mod.load()
    enabled = set(state["modules"]) if state_mod.may_start(state) else set()
    found = any(filesystem_drivers().values())
    fs_level = capability.FULL if ("fs" in enabled and found) else (capability.FALLBACK if "fs" in enabled else capability.NONE)
    repo_level = None if repository_ok is None else (capability.FULL if repository_ok else capability.NONE)

    def remote_level(key: str) -> int | None:
        if remote is None:
            return None
        return capability.FULL if remote.get(key) else capability.FALLBACK

    rows: list[tuple[str, dict[str, int | None], str]] = [
        ("mount", {"driver": fs_level, "repository": repo_level}, "needs the fs module and a filesystem driver"),
        ("range reads", {"driver": capability.FULL if "io" in enabled else capability.NONE, "remote": remote_level("range_reads")},
         "a registry without range support is read whole, piece by piece"),
        ("batch download", {"driver": capability.FULL if "io" in enabled else capability.NONE, "remote": remote_level("batch_download")},
         "without it many small pieces are fetched one by one"),
        ("verified cache", {"driver": capability.FULL if "cache" in enabled else capability.FALLBACK if enabled else capability.NONE}, "without the cache module a mount keeps verified pieces only while mounted"),
        ("workload tokens", {"driver": capability.FULL if enabled else capability.NONE, "edition": capability.FULL if edition == "main" else capability.NONE,
                             "remote": remote_level("workload_tokens")}, "Kubernetes workloads need AV Main and a registry that issues them"),
        ("gpu loading", {"driver": capability.FULL if "accel" in enabled else capability.NONE}, "needs the accel module and a supported graphics card"),
    ]
    out = []
    for name, layers, note in rows:
        present = {k: v for k, v in layers.items() if v is not None}
        out.append({"name": name, "layers": present, "effective": capability.effective(list(present.values())), "note": note})
    return {"driver": {"version": driver_version(), "state": state_mod.summary(state)["state"], "modules": list(state["modules"]),
                       "filesystem": filesystem_drivers()}, "capabilities": out}


CLASSES = ("local repository", "remote connectivity", "permissions", "cache", "filesystem adapter", "version compatibility", "storage format")


def hardware(tune: bool = False) -> dict[str, Any]:
    """What this machine has and what the Driver uses for which job. `tune` measures it (under a minute)."""
    facts = storage.hardware_facts()
    topology = topology_mod.detect()
    config = config_mod.load()
    workers = int(config_mod.effective_limits(config)["workers"])
    plan = cpuplan.workers(len(topology.allowed), topology.quota, workers, False, pools_mod.low_memory(storage.available_memory_mb()))
    tuning = select_mod.tune_machine(facts) if tune else select_mod.load(facts)
    return {"cpu": facts.get("cpu"), "ram_gb": facts.get("ram_gb"), "gpu": facts.get("gpu"), "sha": facts.get("sha"),
            "topology": topology.to_dict(), "workers": dict(zip(("hash", "decode", "disk"), plan)),
            "transfer_cpus": cpuplan.affinity(topology.groups, topology.big, topology.allowed, False), "cards": probe.cards(),
            "disk": disk_mod.kind(driver_home()), "pcie": disk_mod.pcie_links(),
            "direct_storage": direct.available() or "works for plain files",
            "tuned": bool(tuning.get("choices")), "choices": tuning.get("choices", {})}


def forget_rights() -> None:
    """A sign-out or lock: cached registry data needs a fresh proof of the right to read it."""
    root = driver_home() / "cache"
    cache = Cache(root, budget_bytes=1 << 62)  # no budget: nothing is dropped, only rights
    try:
        cache.revoke_remote()
    finally:
        cache.close()


def open_cache() -> Cache:
    """The disk cache with the configured budget, free-space floor and verification mode."""
    config = config_mod.load()
    limits = config_mod.effective_limits(config)
    plain = os.environ.get("AV_DRIVER_CPU", "auto").lower() == "scalar"  # the portable kernels only
    storage.prefer_ungroup("scalar" if plain else select_mod.choice("ungroup", "auto"))
    layout = topology_mod.detect()
    most = cpuplan.workers(len(layout.allowed), layout.quota, os.cpu_count() or 1, False, pools_mod.low_memory(storage.available_memory_mb()))[0]
    return Cache(driver_home() / "cache", budget_bytes=int(limits["disk_cache_gb"] * 2**30), min_free_bytes=int(limits.get("min_free_gb", 0) * 2**30),
                 verify=config_mod.repeat_check(config)[0], read_block=int(select_mod.choice("read_block", str(1 << 20))),
                 hash_workers=1 if plain else min(most, int(select_mod.choice("hash_workers", str(min(4, os.cpu_count() or 1))))))


def cache_stats() -> dict[str, Any]:
    cache = open_cache()
    try:
        stats = cache.stats()
        hot = cache.root / "hot"
        stats["hot_bytes"] = sum(p.stat().st_size for p in hot.iterdir() if p.is_file() and "." not in p.name) if hot.is_dir() else 0
        return stats
    finally:
        cache.close()


def cache_clear() -> dict[str, Any]:
    """Drops every cached object that is not pinned or open. Returns what was dropped."""
    cache = open_cache()
    try:
        before = cache.used()
        dropped = cache.evict(0)
        hot = cache.root / "hot"
        hot_freed = 0
        for path in list(hot.iterdir()) if hot.is_dir() else []:  # copies of dropped pieces go too; the pieces were the originals
            if path.is_file():
                hot_freed += path.stat().st_size if "." not in path.name else 0
                path.unlink(missing_ok=True)
        shutil.rmtree(cache.root / "archives", ignore_errors=True)  # lists kept by `cache warm --archives`
        return {"dropped": len(dropped), "freed_bytes": before - cache.used() + hot_freed}
    finally:
        cache.close()


def cache_verify() -> dict[str, Any]:
    cache = open_cache()
    try:
        return cache.verify_all()
    finally:
        cache.close()


def cache_pin(name: str, digests: list[str], unpin: bool = False, ttl: float | None = None) -> dict[str, Any]:
    """Pins (or unpins) digests under `name`; `ttl` seconds make the pin end by itself."""
    cache = open_cache()
    try:
        for digest in digests:
            cache.path_of(digest)  # refuses anything that is not a digest
            if unpin:
                cache.unpin(name, digest)
            else:
                cache.pin(name, digest, ttl)
        if unpin and not digests:
            cache.unpin(name)
        return {"name": name, "digests": digests, "unpinned": unpin}
    finally:
        cache.close()


def cache_quota(scope: str, size: int | None = None, remove: bool = False) -> dict[str, Any]:
    """Shows what `scope` (a workload or user) may hold and holds now; with `size` sets the cap, with `remove` lifts it."""
    if size is not None and size < 0:
        raise DriverError("validation", "a quota cannot be negative")
    cache = open_cache()
    try:
        if remove:
            cache.set_quota(scope, None)
        elif size is not None:
            cache.set_quota(scope, size)
        return {"scope": scope, "quota_bytes": cache.quota_of(scope), "used_bytes": cache.usage(scope)}
    finally:
        cache.close()


def cache_priority(digests: list[str], priority: int, repository: Any = None, ref: str = "HEAD",
                   paths: list[str] | None = None) -> dict[str, Any]:
    """Objects with a higher priority are evicted later (0 is the default). Name them one by one, or give a repository: then
    every piece of `ref` counts, or of the `paths` in it."""
    if repository is not None:
        digests = [*digests, *warm_mod.pieces_for(repository.resolve(ref), paths or ())]
    if not digests:
        raise DriverError("validation", "name objects, or a repository with --repo (and --path for part of it)")
    cache = open_cache()
    try:
        for digest in digests:
            cache.path_of(digest)
            cache.prefer(digest, priority)
        return {"digests": digests, "priority": priority}
    finally:
        cache.close()


def cache_warm(repository: Any, scope: str, ref: str, paths: list[str] | None = None, layers: list[str] | None = None,
               archives: bool = False) -> dict[str, Any]:
    """Downloads the pieces of `ref` (all files, or the chosen paths and layers) into the cache. `repository` comes from
    `av_sdk.storage.open_repository` or `open_remote`; `scope` names who is allowed to read what arrives.
    `archives` also reads the list of members of every chosen archive once and keeps it, for versions that stored none."""
    modules = state_mod.load()["modules"]
    if modules and "cache" not in modules:
        raise DriverError("module_disabled", "the cache module is not enabled, so there is nothing to warm: av driver enable cache")
    snapshot = repository.resolve(ref)
    needed = warm_mod.pieces_for(snapshot, paths or (), layers or ())
    cache = open_cache()
    limits = config_mod.effective_limits(config_mod.load())
    engine = Engine(source_of(repository), cache.partial_dir(), workers=config_mod.engine_workers(limits), inflight_bytes=int(limits["inflight_mb"]) << 20,
                    bytes_per_second=(int(limits["bandwidth_mbps"]) * 125_000) if limits.get("bandwidth_mbps") else None)
    try:
        service = ObjectService(cache, engine, scope, MemoryCache(0))
        cached = [d for d in needed if cache.may_read(scope, d)]
        futures = service.warm(needed)
        failed = []
        for future in futures:
            try:
                future.result()
            except Exception as exc:
                failed.append(str(exc))
        fetched = len(futures) - len(failed)
        indexed, unreadable = 0, []
        if archives and not failed:
            reader = archive_mod.Archives(lambda entry, offset, length: read_entry(entry, service, None, offset, length))
            for path, entry in warm_mod.chosen_files(snapshot, paths or ()).items():
                if not archive_mod.is_archive(path):
                    continue
                try:
                    archive_mod.save(entry.hash, reader.index(entry))
                    indexed += 1
                except DriverError as exc:  # one broken archive does not fail the others; it stays a plain file
                    unreadable.append(str(exc))
        return {"commit": snapshot.commit, "files": len(snapshot.files), "pieces": len(needed), "already_cached": len(cached),
                "fetched": fetched, "failed": failed, "bytes": sum(needed.values()), "ok": not failed,
                "indexed_archives": indexed, "unreadable_archives": unreadable}
    finally:
        engine.close()
        cache.close()


def cache_plan(repository: Any, scope: str, ref: str, paths: list[str] | None = None, layers: list[str] | None = None) -> dict[str, Any]:
    """What a mount or warm-up of `ref` would have to download; nothing is fetched."""
    snapshot = repository.resolve(ref)
    needed = warm_mod.pieces_for(snapshot, paths or (), layers or ())
    cache = open_cache()
    try:
        cached = {digest for digest in needed if cache.may_read(scope, digest)}
    finally:
        cache.close()
    held = getattr(repository.objects, "has", lambda _digest: False)  # only a local repository has its own store
    local = {digest for digest in needed if digest not in cached and held(digest)}
    download = sum(size for digest, size in needed.items() if digest not in cached and digest not in local)
    return {"commit": snapshot.commit, "files": len(snapshot.files), "pieces": len(needed), "bytes": sum(needed.values()),
            "cached_pieces": len(cached), "local_pieces": len(local), "download_bytes": download}


def inspect_file(repository: Any, path: str, ref: str = "HEAD") -> dict[str, Any]:
    """How one file of a commit is stored and what partial access that allows."""
    snapshot = repository.resolve(ref)
    entry = snapshot.files.get(path)
    if entry is None:
        raise DriverError("not_found", f"{path} is not in {snapshot.commit[:12]}")
    if entry.kind == "layered":
        access = "single tensors, and only the layers that are read"
    elif entry.kind == "chunked":
        access = "only the chunks a read touches"
    elif entry.blocks:
        access = "only the 1 MiB blocks a read touches"
    else:
        access = "the whole file before the first byte"
    packed = None  # a registry does not say how it stores its objects
    raw = getattr(repository.objects, "raw_path_or_none", None)
    if raw is not None:
        packed = sum(1 for piece in entry.pieces if repository.objects.has(piece.digest) and raw(piece.digest) is None)
    return {"path": path, "commit": snapshot.commit, "size": entry.size, "type": entry.type, "kind": entry.kind,
            "pieces": len(entry.pieces), "block_checksums": bool(entry.blocks or any(piece.blocks for piece in entry.pieces)), "compressed_pieces": packed,
            "partial_access": access}


def job_seal(repository: Any, scope: str, ref: str, repo: str, out: str, days: float = 30) -> dict[str, Any]:
    """Pins `ref`, downloads and verifies its files, protects them from eviction until release or expiry, and writes the
    job file."""
    from av_driver import jobs

    modules = state_mod.load()["modules"]
    if modules and "cache" not in modules:
        raise DriverError("module_disabled", "a sealed job keeps its files in the cache: av driver enable cache")
    snapshot = repository.resolve(ref)
    bundle = jobs.build(snapshot, repo if "://" in repo else os.path.abspath(repo), days)
    pieces = {p.digest: p.size for entry in snapshot.files.values() for p in entry.pieces}
    cache = open_cache()
    if sum(pieces.values()) > cache.budget:
        cache.close()
        raise DriverError("validation", f"the job needs {sum(pieces.values())} bytes of cache and the limit is {cache.budget}")
    limits = config_mod.effective_limits(config_mod.load())
    engine = Engine(source_of(repository), cache.partial_dir(), workers=config_mod.engine_workers(limits), inflight_bytes=int(limits["inflight_mb"]) << 20)
    try:
        for digest in pieces:  # before the download, so nothing that arrived is evicted by what comes next
            cache.pin(jobs.pin_name(bundle["job"]), digest, days * 86400)
        service = ObjectService(cache, engine, scope, MemoryCache(0))
        for future in service.warm(pieces):
            future.result()
        for digest, size in pieces.items():
            with service.get(digest, size):
                pass
        jobs.finish(bundle, getattr(repository, "root", None), Path(out))
    except BaseException:
        cache.unpin(jobs.pin_name(bundle["job"]))
        raise
    finally:
        engine.close()
        cache.close()
    return {"job": bundle["job"], "commit": bundle["commit"], "files": len(bundle["files"]), "bytes": sum(pieces.values()),
            "expires": bundle["expires"], "signed": "signature" in bundle, "path": os.path.abspath(out)}


def job_source(bundle_path: str, repo: str | None = None) -> str:
    """The repository a job reads from: the one given, else the one it was sealed from."""
    from av_driver import jobs

    return repo or str(jobs.load(Path(bundle_path))["repo"])


def job_run(bundle_path: str, command: list[str], repository: Any, at: str | None = None, require_signed: bool = False,
            signer: str | None = None, repo: str | None = None, repo_spec: Any = None) -> dict[str, Any]:
    """Mounts exactly the sealed version (`--guarantee complete`), runs `command` and writes the receipt beside the job file.
    `exit_code` is the command's own."""
    from av_driver import jobs

    source = Path(bundle_path)
    bundle = jobs.load(source)
    trust = jobs.checked(bundle, require_signed, signer)
    jobs.admit(bundle, repository.resolve(str(bundle["commit"])), trust["released"])
    made = None
    if at is None:
        made = driver_home() / "jobs" / f"mnt-{bundle['job']}-{os.getpid()}"
        made.mkdir(parents=True, exist_ok=True)
    path = os.path.abspath(at or str(made))
    try:
        record = mount(path, getattr(repository, "root", None), repo=job_source(bundle_path, repo), repo_spec=repo_spec,
                       ref=str(bundle["commit"]), mode="read-only", guarantee="complete")
        try:
            code = jobs.run_command(command, path)
        finally:
            try:
                served = receipt(record["id"])
            finally:
                unmount(record["id"])
            document = {**served, "job": bundle["job"]}
            document.pop("signature", None)
            document["complete"] = True
            signature = None if getattr(repository, "root", None) is None else storage.sign_document(document, repository.root)
            if signature is not None:
                document["signature"] = signature
            atomic_write_json(jobs.receipt_path(source), document)
    finally:
        if made is not None and made.is_dir() and not any(made.iterdir()):
            made.rmdir()
    return {"job": bundle["job"], "exit_code": code, "receipt": str(jobs.receipt_path(source).resolve()),
            "files_read": len(document["files"]), "signed": trust["signed"]}


def job_verify(bundle_path: str, repository: Any | None, require_signed: bool = False, signer: str | None = None) -> dict[str, Any]:
    """Checks the job file, the version it names (when a repository is given) and the receipt beside it (when there is one)."""
    from av_driver import jobs

    source = Path(bundle_path)
    bundle = jobs.load(source)
    trust = jobs.checked(bundle, require_signed, signer)
    problems: list[str] = []
    if repository is not None:
        try:  # released or expired says nothing about whether the files still match
            jobs.admit(bundle, repository.resolve(str(bundle["commit"])), released=False, now=0)
        except (DriverError, storage.StorageError) as error:
            problems.append(str(error))
    ran = jobs.receipt_path(source)
    files_read = None
    if ran.is_file():
        served = receipts_mod.load(ran)
        files_read = len(served.get("files", []))
        problems += jobs.compare_receipt(bundle, served)
        if "signature" in served:
            valid, reason = storage.verify_document(served)
            if not valid:
                problems.append(f"the receipt's signature does not hold: {reason}")
    return {"job": bundle["job"], "commit": bundle["commit"], "ok": not problems, "problems": problems,
            "signed": trust["signed"], "signer": trust["signer"], "released": trust["released"],
            "expired": time.time() >= int(bundle["expires"]), "files": len(bundle["files"]), "files_read": files_read}


def job_release(bundle_path: str) -> dict[str, Any]:
    from av_driver import jobs

    bundle = jobs.load(Path(bundle_path))
    jobs.checked(bundle)
    cache = open_cache()
    try:
        jobs.release(bundle, cache)
    finally:
        cache.close()
    return {"job": bundle["job"], "released": True}


def open_address(url: str, repo: str | None = None, ref: str | None = None, require_pinned: bool = False) -> Any:
    """The version and file an `av://` address names, read without a mount. Close the answer when done (`addresses.Opened`)."""
    state = state_mod.load()
    if state["off"]:
        raise DriverError("switched_off", "AV Driver is switched off. Switch it on with: av driver on")
    if not state_mod.may_start(state):
        raise DriverError("module_disabled", "AV Driver is not enabled. Enable it with: av driver enable")
    from av_driver import addresses
    from av_driver.security import access

    token = os.environ.get(access.TOKEN_ENV)
    if token:  # an agent reads what a rule allows it to read, named by the address
        access.require(token, [url], agents.READ, "open")
    return addresses.open_address(url, repo=repo, ref=ref, require_pinned=require_pinned)


def mount(path: str, repo_root: str | None = None, **options: Any) -> dict[str, Any]:
    """Mount a snapshot at `path`. The checks come in the order a user can fix them: the mount point, the module, the
    filesystem driver."""
    problem = mountpoint.problem(path, repo_root)
    if problem:
        raise DriverError("mountpoint_invalid", problem)
    state = state_mod.load()
    if state["off"]:
        raise DriverError("switched_off", "AV Driver is switched off. Switch it on with: av driver on")
    if "fs" not in state["modules"] or not state_mod.may_start(state):
        raise DriverError("module_disabled", "the fs module is not enabled. Enable it with: av driver enable fs")
    if not any(filesystem_drivers().values()):
        raise DriverError("driver_required", "no filesystem driver is installed. Install it with: av driver install --filesystem")
    repo, source = options.get("repo"), options.get("source")
    if not repo and not source:
        raise DriverError("validation", "a mount needs --repo or --source")
    spec = {"path": os.path.abspath(path),
            **{k: v for k, v in options.items() if k not in ("repo", "repo_spec", "source", "allow_private")}}
    if source:
        # the runtime is another process: it gets this program's credentials over the authenticated channel, in memory only
        names = storage.data_sources().VARIABLES
        spec.update(source=source if "://" in source else os.path.abspath(source), allow_private=bool(options.get("allow_private")),
                    env={name: os.environ[name] for name in names if os.environ.get(name)})
    else:
        spec["repo"] = _repo_spec(str(repo), options.get("repo_spec"))
    runtime_mod.ensure_runtime()
    from av_driver.core import ipc

    with ipc.Client(timeout=130) as client:
        return dict(client.call("mount", spec))


def _repo_spec(repo: str, resolved: Any) -> dict[str, Any]:
    """The repository as the runtime opens it. A registry's address and credential are resolved by the CLI (the Driver may not
    import its credential lookup) and handed in as `resolved`."""
    if "://" not in repo:
        return {"kind": "local", "root": os.path.abspath(repo)}
    if callable(resolved):
        resolved = resolved()
    if not resolved:
        raise DriverError("validation", f"'{repo}' needs a resolved registry address; use the av command line or pass repo_spec")
    return dict(resolved)


def unmount(target: str, discard: bool = False) -> dict[str, Any]:
    """Take a mount down (by path, name or id). Running reads finish first, within a deadline."""
    from av_driver.core import ipc

    if runtime_mod.running() is None:
        raise DriverError("not_found", f"nothing is mounted as {target}")
    with ipc.Client(timeout=70) as client:
        return dict(client.call("unmount", {"target": target, "discard": discard}))


def _call(method: str, params: dict[str, Any], timeout: float = 60) -> Any:
    from av_driver.core import ipc

    if runtime_mod.running() is None:
        raise DriverError("not_found", f"nothing is mounted as {params.get('target')}")
    with ipc.Client(timeout=timeout) as client:
        return client.call(method, params)


def overlay_diff(target: str) -> dict[str, list[str]]:
    return dict(_call("diff", {"target": target}))


def overlay_commit(target: str, message: str, branch: str | None = None, push: bool = False, allow_open: bool = False,
                   into: str | None = None) -> dict[str, Any]:
    return dict(_call("commit", {"target": target, "message": message, "branch": branch, "push": push, "allow_open": allow_open,
                                 "into": None if into is None else os.path.abspath(into)}, 620))


def sync(target: str) -> dict[str, Any]:
    """Commits and sends what a write-back mount holds, now."""
    return dict(_call("sync", {"target": target}, 620))


def refresh(target: str) -> dict[str, Any]:
    """Looks the ref or the source's listing up again; refused while files of the mount are open."""
    return dict(_call("refresh", {"target": target}, 130))


def adopt(target: str, into: str, message: str, branch: str | None = None, push: bool = False) -> dict[str, Any]:
    """Commits a data folder into a repository."""
    return dict(_call("adopt", {"target": target, "into": os.path.abspath(into), "message": message, "branch": branch,
                                "push": push}, 3600))


def kernel_status() -> dict[str, Any]:
    from av_driver import kernel

    return kernel.status()


def kernel_plan(action: str, source: str | None = None) -> dict[str, Any]:
    """What installing or removing the Linux module would run."""
    from av_driver import kernel

    found = kernel.status()
    if not found["available"]:
        raise DriverError("validation", found["note"])
    steps = kernel.install_steps(kernel.source_folder(source)) if action == "install" else kernel.remove_steps()
    missing = [name for name, there in (("the kernel headers", found["headers"]), ("dkms", found["dkms"])) if not there]
    return {"action": action, "steps": steps, "missing": missing if action == "install" else [],
            "root": getattr(os, "geteuid", lambda: 1)() == 0, "kernel": found["kernel"]}


def kernel_run(plan: dict[str, Any]) -> dict[str, Any]:
    from av_driver import kernel

    if plan["missing"]:
        raise DriverError("driver_required", f"install {' and '.join(plan['missing'])} with your package manager first")
    if not plan["root"]:
        raise DriverError("validation", "this needs root: run the same command with sudo, or the listed commands yourself")
    kernel.run_steps(plan["steps"])
    return kernel.status()


def overlay_discard(target: str) -> dict[str, Any]:
    return dict(_call("discard", {"target": target}))


def metrics(listen: str | None = None, off: bool = False) -> dict[str, Any]:
    """Shows the metrics, switches the endpoint on (`listen`) or off. A token for a network address is returned once."""
    from av_driver.core import metrics as metrics_mod

    made: dict[str, Any] = {}
    if off:
        metrics_mod.switch_off()
    elif listen is not None:
        state = state_mod.load()
        if not state_mod.may_start(state):
            raise DriverError("module_disabled", "AV Driver is not enabled. Enable it with: av driver enable")
        made = metrics_mod.switch_on(listen)
        runtime_mod.ensure_runtime()
    wanted = metrics_mod.settings()
    found: dict[str, Any] = {"enabled": wanted is not None, "listen": None if wanted is None else wanted["listen"],
                             "listening": None, "token": made.get("token"), "text": None}
    if runtime_mod.running() is not None:
        from av_driver.core import ipc

        with ipc.Client(timeout=30) as client:
            answer = client.call("metrics", {"apply": listen is not None or off})
        found.update(listening=answer["listening"] or (found["listen"] if wanted else None), text=answer["text"])
    return found


def hint(target: str, pattern: str | None, shards: str | None = None) -> dict[str, Any]:
    return dict(_call("hint", {"target": target, "pattern": pattern, "shards": shards}))


def provenance(path: str) -> dict[str, Any]:
    """Where the bytes of the mounted file at `path` came from (`driver-provenance-1.0`). Asking reads nothing."""
    wanted = Path(os.path.abspath(path))
    for mounted in mounts():
        point = Path(mounted["path"])
        if point in wanted.parents:
            return dict(_call("provenance", {"target": mounted["id"], "file": wanted.relative_to(point).as_posix()}))
    raise DriverError("not_found", f"'{path}' is not a file in a mounted folder")


def why(path: str) -> dict[str, Any]:
    """Why reading the mounted file at `path` was slow. Asking reads nothing."""
    wanted = Path(os.path.abspath(path))
    for mounted in mounts():
        point = Path(mounted["path"])
        if point in wanted.parents:
            return dict(_call("why", {"target": mounted["id"], "file": wanted.relative_to(point).as_posix()}))
    raise DriverError("not_found", f"'{path}' is not a file in a mounted folder")


def restore_points(target: str, action: str = "list", number: int = 0) -> dict[str, Any]:
    """The restore points of an editable folder: `list`, `create`, or `restore` to point `number` (0 = the newest one)."""
    if action == "restore" and not number:
        listed = _call("restore", {"target": target, "action": "list"})["points"]
        if not listed:
            raise DriverError("not_found", "this folder has no restore point yet")
        number = int(listed[0]["id"])
    return dict(_call("restore", {"target": target, "action": action, "number": number}))


def receipt(target: str) -> dict[str, Any]:
    """What a mount has served so far. After the unmount the mount's id still opens the stored receipt."""
    stored = driver_home() / "receipts" / f"{Path(target).name}.json"
    if runtime_mod.running() is None or (stored.is_file() and not any(target in (m["id"], m.get("name"), m["path"]) for m in mounts())):
        if stored.is_file():
            return receipts_mod.load(stored)
    return dict(_call("receipt", {"target": target}))


def verify_receipt(path: str, repo_root: str | None = None) -> dict[str, Any]:
    """Checks a receipt's signature and, with a repository, that its commits hold exactly the files it names."""
    document = receipts_mod.load(Path(path))
    repository = storage.open_repository(repo_root) if repo_root else None
    return receipts_mod.verify(document, repository)


def learning(action: str = "status") -> dict[str, Any]:
    """Learned loading: `status`, `on`, `off` or `clear`. What was learned never leaves this PC."""
    if action in ("on", "off"):
        return learn_mod.set_on(action == "on")
    return learn_mod.clear() if action == "clear" else learn_mod.status()


def repair(action: str = "status", repo: str | None = None) -> dict[str, Any]:
    """Self-repair: `status`, `run` (a full pass now, at full speed), `on` or `off`."""
    if action in ("on", "off"):
        return repair_mod.set_on(action == "on")
    if action == "run":
        cache = open_cache()
        try:
            repair_mod.run_pass(cache, roots=[repo] if repo else None, throttle=1.0)
        finally:
            cache.close()
    return repair_mod.status()


def safe_mode(action: str = "status") -> dict[str, Any]:
    """Safe mode: `status`, or `leave` (only the user does that)."""
    if action == "leave":
        return safemode_mod.leave()
    return safemode_mod.status()


def mounts() -> list[dict[str, Any]]:
    """The mounts of the running runtime (none when it is not running; asking never starts it)."""
    from av_driver.core import ipc

    if runtime_mod.running() is None:
        return []
    with ipc.Client() as client:
        return list(client.call("mounts")["mounts"])


def doctor(context: dict[str, Any] | None = None, fix: bool = False) -> dict[str, Any]:
    """Named checks in the seven problem classes, each with the next step. `context` is what the command line knows and the
    Driver may not look up itself: `repository` (None, or {compatible, problem}), `remote` (None, or {status, url, version}),
    `lite_version`. `fix` clears what is safe to clear: a stale runtime endpoint and lock, and old partial downloads.
    `ok` is true when nothing that matters is wrong."""
    context = context or {}
    checks: list[dict[str, Any]] = []

    def check(kind: str, name: str, ok: bool, detail: str, fixit: str = "", blocking: bool = True) -> None:
        checks.append({"class": kind, "name": name, "ok": ok, "detail": detail, "fix": fixit, "blocking": blocking})

    state = state_mod.load()
    installed = state["phase"] != "not_installed"
    check("version compatibility", "installed", installed, "AV Driver is installed" if installed else "AV Driver is not enabled on this machine",
          "" if installed else "av driver install", blocking=False)
    try:
        config = config_mod.load()
        check("version compatibility", "configuration", True, "configuration is valid")
    except DriverError as error:
        config = config_mod.default_config()
        check("version compatibility", "configuration", False, str(error), "pip install -U aether-vault-driver")
    running_core, why = nativecore.describe()
    missing = running_core == "python" and nativecore.choice() == "native"
    check("version compatibility", "compiled core", not missing,
          f"the compiled core runs ({why})" if running_core == "native" else f"Python answers: {why}",
          "av driver config --set core=auto, or install a build with the compiled core" if missing else "", blocking=missing)
    check("version compatibility", "switch", not state["off"], "switched on" if not state["off"] else "switched off", "" if not state["off"] else "av driver on")
    lite = context.get("lite_version")
    if lite and lite != "dev":
        parts = [int(p) for p in lite.split(".")[:2] if p.isdigit()]
        fits = len(parts) == 2 and (parts[0], parts[1]) >= (1, 15) and parts[0] < 2
        fits = fits or (".dev" in lite and parts < [1, 15])  # an unreleased checkout, as the package requirement allows
        check("version compatibility", "AV Lite", fits, f"AV Lite {lite} is inside this Driver's range" if fits else f"AV Lite {lite} is outside >=1.15,<2",
              "" if fits else "pip install -U aether-vault-lite", blocking=False)
    endpoint = runtime_mod.running()
    if endpoint is not None:
        same = endpoint.get("driver") == driver_version() and endpoint.get("protocol") == 1
        check("version compatibility", "runtime", same, "the running runtime matches this Driver" if same else
              f"the running runtime is {endpoint.get('driver')} (protocol {endpoint.get('protocol')}), this is {driver_version()}", "" if same else "av driver restart")
    from av_sdk.storage import CONTRACT_VERSION

    check("storage format", "storage contract", True, f"storage contract {CONTRACT_VERSION[0]}.{CONTRACT_VERSION[1]}", blocking=False)
    repository = context.get("repository")
    if repository is None:
        check("local repository", "repository", True, "no repository here; nothing to check", blocking=False)
    else:
        check("local repository", "repository", bool(repository.get("compatible")), "the repository is readable" if repository.get("compatible") else str(repository.get("problem")),
              "" if repository.get("compatible") else "update aether-vault to open this repository")
        check("storage format", "repository format", bool(repository.get("compatible")), "the repository's storage format is supported" if repository.get("compatible")
              else "the repository uses a storage-format capability this version does not know", "" if repository.get("compatible") else "pip install -U aether-vault-lite")
    remote = context.get("remote")
    if remote is None:
        check("remote connectivity", "remote", True, "no remote configured", blocking=False)
    else:
        reachable = remote.get("status") == "reachable"
        check("remote connectivity", "remote", reachable, f"{remote.get('url')} answers" if reachable else f"{remote.get('url')} did not answer",
              "" if reachable else "check the network or the registry; cached data keeps working offline", blocking=False)
        if reachable and "driver" in remote:
            has = bool(remote["driver"])
            check("storage format", "registry support", has, "the registry reads single ranges and batches" if has else "the registry is older: pieces are read whole",
                  "" if has else "update the registry for partial reads", blocking=False)
    home = driver_home()
    home.mkdir(parents=True, exist_ok=True)
    try:
        probe = home / ".probe"
        probe.write_bytes(b"x")
        probe.unlink()
        check("permissions", "driver folder", True, f"{home} is writable")
    except OSError as error:
        check("permissions", "driver folder", False, f"{home} is not writable: {error}", "fix the folder's permissions")
    secret = ipc.run_dir() / "secret"
    if secret.is_file() and sys.platform != "win32":  # pragma: no cover - POSIX file modes, tested on Linux CI
        mode = secret.stat().st_mode & 0o077
        check("permissions", "runtime secret", mode == 0, "only you can read the runtime secret" if mode == 0 else "other users can read the runtime secret",
              "" if mode == 0 else f"chmod 600 {secret}")
    cache = home / "cache"
    free_gb = shutil.disk_usage(home).free / 2**30
    need = config_mod.effective_limits(config).get("min_free_gb", 0)
    check("cache", "free disk", free_gb >= need, f"{free_gb:.0f} GB free", "" if free_gb >= need else f"free at least {need} GB", blocking=False)
    quarantine = cache / "quarantine"
    damaged = len(list(quarantine.iterdir())) if quarantine.is_dir() else 0
    check("cache", "quarantine", damaged == 0, "no damaged cache entries" if not damaged else f"{damaged} damaged cache entries were set aside",
          "" if not damaged else "av driver cache verify", blocking=False)
    drivers = filesystem_drivers()
    found = [name for name, there in drivers.items() if there]
    check("filesystem adapter", "filesystem driver", bool(found), f"found: {', '.join(found)}" if found else f"none of {', '.join(drivers)} is installed",
          "" if found else "av driver install --filesystem", blocking=False)
    try:
        failed = [f"{job}: {found['name']}" for job, choice in select_mod.load().get("choices", {}).items()
                  for found in choice.get("candidates", []) if found.get("usable") and not found.get("passed")]
    except DriverError as error:
        failed = [str(error)]
    check("version compatibility", "tuning self-test", not failed,
          "every implementation that was measured gave the right result" if not failed else f"not used, wrong or failing: {', '.join(failed)}",
          "" if not failed else "av driver hardware --tune", blocking=False)
    fixed: list[str] = []
    safe = safemode_mod.status()
    check("filesystem adapter", "safe mode", not safe["safe"], f"on after {safe['crashes']} crashes: {safe['reason']}" if safe["safe"] else "off",
          "look at the log, then: av driver safe-mode leave", blocking=False)
    if fix:
        from av_driver.fs import manager as manager_mod

        if endpoint is None and manager_mod.read_records():
            fixed.append(f"released {len(manager_mod.release_stale())} mount(s) of a runtime that is gone")
        if endpoint is None and ((ipc.run_dir() / "endpoint.json").exists() or runtime_mod.lock_path().exists()):
            runtime_mod.stop_runtime()
            fixed.append("removed a stale runtime endpoint and lock")
        partial = cache / "partial"
        old = [p for p in partial.iterdir() if time.time() - p.stat().st_mtime > 3600] if partial.is_dir() else []
        for item in old:
            item.unlink()
        if old:
            fixed.append(f"removed {len(old)} old partial downloads")
        stray = area_mod.sweep_store(runtime_mod.pid_alive)
        if stray:
            fixed.append(f"removed {len(stray)} files a stopped process left in the cache")
    for name in state["modules"]:  # what each switched-on module says about itself; it never blocks the others
        for number, problem in enumerate(catalogue.MODULES[name].health()):
            check("version compatibility", f"module {name}" + (f" {number + 1}" if number else ""), False, problem, "", blocking=False)
    return {"ok": all(c["ok"] for c in checks if c["blocking"]), "classes": list(CLASSES), "checks": checks, "fixed": fixed}


# -- sharing with your own computers ----------------------------------------------------------------------------------

def _peers() -> tuple[Any, Any]:
    from av_driver.peer import client, store

    if "peer" not in state_mod.load()["modules"]:
        raise DriverError("module_disabled", "the peer module is not enabled. Enable it with: av driver enable peer")
    return client, store


def peer_listen(address: str) -> None:
    """Where this computer answers its neighbours: a private address and a port."""
    client, store = _peers()
    from av_driver.peer import identity

    identity.check_address(client.split_address(address)[0])
    store.listen(address)


def peer_code() -> dict[str, Any]:
    """A one-time code for the other computer. This one must listen, so it says where."""
    client, store = _peers()
    address = store.load()["listen"]
    if not address:
        raise DriverError("validation", "say where this computer can be reached: av driver peer pair --listen ADDRESS:PORT")
    mine = client.my_identity()
    code = store.new_code(address, mine.fingerprint)
    runtime_mod.ensure_runtime()
    from av_driver.peer import host

    return {"code": code, "address": address, "fingerprint": mine.fingerprint, "valid_seconds": store.CODE_SECONDS,
            "paused": host.paused_for(address)}


def peer_offer(code: str) -> dict[str, str]:
    """What a code names, before anything is sent to it."""
    offer: dict[str, str] = _peers()[1].read_code(code)
    return offer


def peer_pair(code: str, at: str = "") -> dict[str, str]:
    client, store = _peers()
    listen = store.load()["listen"] or ""
    result: dict[str, str] = client.pair(code, platform.node() or "peer", listen, at=at)
    if listen and store.load()["shares"]:
        runtime_mod.ensure_runtime()
    return result


def peer_list() -> dict[str, Any]:
    _client, store = _peers()
    data = store.load()
    from av_driver.peer import host

    return {"listen": data["listen"], "shares": data["shares"],
            "paused": bool(data["listen"]) and host.paused_for(data["listen"]),
            "peers": [{"name": name, "address": p["address"], "fingerprint": p["fingerprint"], "revoked": p["revoked"]}
                      for name, p in data["peers"].items()]}


def peer_share(path: str) -> dict[str, str]:
    _client, store = _peers()
    repository = storage.open_repository(path)
    if not repository.project_id:
        raise DriverError("validation", "this repository has no project id")
    store.share(repository.project_id, str(repository.root))
    if store.load()["listen"]:
        runtime_mod.ensure_runtime()
    return {"project_id": repository.project_id, "root": str(repository.root)}


def peer_unshare(project: str) -> dict[str, str]:
    """`project` is the project id, or the repository's folder."""
    _client, store = _peers()
    if project not in store.load()["shares"] and os.path.isdir(project):
        project = storage.open_repository(project).project_id
    store.unshare(project)
    return {"project_id": project}


def peer_revoke(name: str) -> dict[str, str]:
    """Takes effect at once: the running listener reads the list on every connection."""
    _peers()[1].revoke(name)
    return {"name": name}


# -- a cache across a group of computers -----------------------------------------------------------------------------

def _fabric() -> tuple[Any, Any]:
    from av_driver.fabric import client, group

    if "fabric" not in state_mod.load()["modules"]:
        raise DriverError("module_disabled", "the fabric module is not enabled. Enable it with: av driver enable fabric")
    return client, group


def _listen_checked(listen: str) -> str:
    from av_driver.peer import client, identity

    identity.check_address(client.split_address(listen)[0])
    return listen


def _started() -> None:
    runtime_mod.ensure_runtime()


def fabric_create(listen: str, name: str = "", copies: int = 2) -> dict[str, Any]:
    _client, group = _fabric()
    group.create(name or platform.node() or "node", _listen_checked(listen), copies)
    _started()
    return fabric_status()


def fabric_join(listen: str, token: str = "", registry: str = "", name: str = "", copies: int = 2) -> dict[str, Any]:
    client, group = _fabric()
    if bool(token) == bool(registry):
        raise DriverError("validation", "join with a token, or with --registry URL")
    name = name or platform.node() or "node"
    if registry:
        group.join_registry(registry, name, _listen_checked(listen), copies)
    else:
        client.join(token, name, _listen_checked(listen))
    _started()
    return fabric_status()


def fabric_leave() -> dict[str, Any]:
    _client, group = _fabric()
    state = group.load()
    if state is None:
        raise DriverError("validation", "this computer is in no group")
    group.forget()
    return {"left": True, "role": state["role"]}


def fabric_token() -> dict[str, Any]:
    _client, group = _fabric()
    return {"token": group.new_token(), "valid_seconds": group.TOKEN_SECONDS}


def fabric_status() -> dict[str, Any]:
    from av_driver.peer import host

    _client, group = _fabric()
    state = group.load()
    if state is None:
        return {"joined": False, "members": []}
    return {"joined": True, "role": state["role"], "name": state["name"], "listen": state["listen"], "copies": state["copies"],
            "registry": state.get("registry", ""), "paused": host.paused_for(state["listen"]),
            "members": [{k: m[k] for k in ("name", "address", "state", "silent_seconds")} for m in group.members(state)]}


def fabric_revoke(name: str) -> dict[str, str]:
    client, group = _fabric()
    state = group.load()
    if state is None or state["role"] == "member":
        raise DriverError("validation", "a node is revoked by the computer that made the group, or through the registry")
    client.authority(state).revoke(name)
    return {"name": name}
