"""Thread and memory budgets, the native core, and the log."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from av_engine import stage_math
from .repo import load_config


_log_level: str | None = None  # asked for by setup_logging, not applied yet


def _av_logger():
    """`logging.getLogger("av")`, with `logging` imported and set up on first use: most commands log nothing."""
    global _log_level
    import logging
    level, _log_level = _log_level, None
    if level == "DEBUG":
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s: %(message)s")
    elif level == "INFO":
        logging.basicConfig(level=logging.INFO, format="%(message)s")
    if level:
        logging.getLogger("av").setLevel(level)
    return logging.getLogger("av")


class _LazyLogger:
    def __getattr__(self, name: str):
        return getattr(_av_logger(), name)


logger = _LazyLogger()


_aether_core = None


_aether_core_load_attempted = False


def _get_aether_core():
    """Lazily import the aether_core pybind11 extension.

    Loading the compiled extension costs real time (~90ms) that no-op commands like a
    fully-cached `add` never recoup, since they never reach a hash/split call. Deferred to
    first actual use instead of importing unconditionally at module load.
    """
    global _aether_core, _aether_core_load_attempted
    if not _aether_core_load_attempted:
        try:
            import aether_core as _ac

            _aether_core = _ac
        except ImportError:
            _aether_core = None
        _aether_core_load_attempted = True
    return _aether_core


_native_threads_configured = False


def cpu_count_for_threading() -> int:
    """CPU count for auto-sizing, cgroup/affinity-aware where Python exposes it -- so a
    CI container with a 2-CPU quota doesn't oversubscribe just because the host has 64."""
    getter = getattr(os, "process_cpu_count", None)  # 3.13+
    if getter is not None:
        n = getter()
        if n:
            return n
    affinity = getattr(os, "sched_getaffinity", None)  # POSIX only
    if affinity is not None:
        try:
            n = len(affinity(0))
            if n:
                return n
        except OSError:
            pass
    return os.cpu_count() or 1


def resolve_threads(repo_root: Path | None, cli_threads: int | None = None) -> int:
    """`--threads` > `AV_THREADS` > `.av/config "threads"` > auto. Returns 0 for "auto"
    (callers pass 0 straight through to `aether_core.set_max_threads`, which already
    treats 0 as hardware_concurrency()); a positive return is an explicit override.
    `AV_THREADS=1` is a real escape hatch, not just "a pool of one" -- callers should treat
    exactly 1 as "take the old single-threaded code path", useful for isolating whether a
    bug is threading-related.
    """
    if cli_threads is not None and cli_threads > 0:
        return cli_threads
    env_val = os.environ.get("AV_THREADS", "").strip()
    if env_val:
        try:
            n = int(env_val)
            if n > 0:
                return n
        except ValueError:
            pass
    if repo_root is not None:
        try:
            cfg_threads = load_config(repo_root).get("threads")
        except Exception:
            cfg_threads = None
        if isinstance(cfg_threads, int) and cfg_threads > 0:
            return cfg_threads
    from av_engine import perfprofile

    profile_threads = perfprofile.profile_value("threads", 0)
    return profile_threads if isinstance(profile_threads, int) and profile_threads > 0 else 0


def python_pool_size(threads: int) -> int:
    """Resolves `resolve_threads()`'s 0="auto" into a concrete Python ThreadPoolExecutor
    size. Capped at 8: SHA-256 hashing is memory-bandwidth-bound well before 8 threads on
    typical hardware, and each in-flight hash holds its own read buffer -- unlike the C++
    pool (capped higher, at 16, in shared_pool()), which does finer-grained per-chunk work."""
    from av_engine import perfprofile

    return stage_math.pool_size(threads, cpu_count_for_threading(), perfprofile.profile_value("python_pool_max", 8))


#: Free RAM kept out of the automatic staging worker cap (`AV_STAGE_RESERVE_MB`), so a box
#: at the edge doesn't get pushed into swap by `av add` itself.
_DEFAULT_STAGE_RESERVE_MB = 256


def _env_int(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def stage_worker_budget_mb() -> int:
    """Worst-case resident memory one staging worker can hold: a 1 MiB read buffer plus a
    layer buffer of up to `AV_STAGE_BUFFER_MB` (bigger layers stream through disk) plus the
    header -- `AV_STAGE_BUFFER_MB + 2`. CDC files need ~9.5 MB, so this over-reserves for
    them; the safetensors case is the one that matters. See development/MEMORY.md."""
    return stage_math.worker_budget_mb(_stage_buffer_cap_bytes())


def effective_stage_workers(threads: int, available_mb: float | None = None) -> int:
    """`python_pool_size()` further capped by what the box can actually hold (V1.6.3):
    `(available_mb - AV_STAGE_RESERVE_MB) // stage_worker_budget_mb()`, then by
    `AV_STAGE_WORKERS_MAX` when set; floor 1. `available_mb` None (no probe on this
    platform) means no RAM cap -- never a guess."""
    pool = python_pool_size(threads)
    if threads == 1:
        return 1
    if available_mb is None:
        from av_engine.sysres import available_mb as probe

        available_mb = probe()
    reserve = _env_int("AV_STAGE_RESERVE_MB", _DEFAULT_STAGE_RESERVE_MB) or 0
    hard_max = _env_int("AV_STAGE_WORKERS_MAX", None)
    if hard_max is None:
        from av_engine import perfprofile

        hard_max = perfprofile.profile_value("stage_workers_max", None)
    return stage_math.stage_workers(threads, pool, available_mb, reserve, stage_worker_budget_mb(), hard_max)


#: The C++ pool's own hard ceiling (`kMaxPoolThreads` in src/core.cpp): a request above it is clamped.
_NATIVE_THREADS_CEILING = 64


def native_threads_cap() -> int:
    """Upper bound for the C++ pool when the thread count is auto: `AV_NATIVE_THREADS_MAX` >
    the active profile's `native_threads_max` > 16 (the historical cap), never above the
    C++ ceiling."""
    cap = _env_int("AV_NATIVE_THREADS_MAX", None)
    if cap is None or cap <= 0:
        from av_engine import perfprofile

        cap = perfprofile.profile_value("native_threads_max", 16)
    return stage_math.native_cap(cap, _NATIVE_THREADS_CEILING)


def configure_native_threads(repo_root: Path | None, cli_threads: int | None = None) -> int:
    """Resolves the effective thread count and configures the C++ core's shared pool to
    match -- once per process (idempotent). Deliberately NOT called from every command's
    entry point: only call this from a path that's already loading `aether_core` anyway
    (currently: `hash_file_safe`, right before its own `aether_core.hash_file` call) so a
    command that never hashes anything still never pays the extension's import cost.
    Returns the resolved count (0=auto) for the caller to also size a Python-side pool via
    `python_pool_size()`. The C++ side always gets an explicit count: its own "auto" is a
    raw `hardware_concurrency()`, blind to the cgroup/affinity quota
    `cpu_count_for_threading()` honors, so a 2-CPU container would otherwise spin up 16
    idle worker threads."""
    global _native_threads_configured
    threads = resolve_threads(repo_root, cli_threads)
    if not _native_threads_configured:
        aether_core = _get_aether_core()
        if aether_core is not None and hasattr(aether_core, "set_max_threads"):
            aether_core.set_max_threads(threads if threads > 0 else min(cpu_count_for_threading(), native_threads_cap()))
        _native_threads_configured = True
    return threads


def release_native_pool() -> None:
    """Joins the C++ shared pool's worker threads (they are recreated on demand). Called
    after a staging batch under the daemon, where the process outlives the command."""
    aether_core = _get_aether_core()
    if aether_core is not None and hasattr(aether_core, "release_pool"):
        aether_core.release_pool()


def setup_logging(verbose: bool, silent: bool) -> None:
    global _log_level
    _log_level = "CRITICAL" if silent else "DEBUG" if verbose else "INFO"
    if verbose or "logging" in sys.modules:
        _av_logger()


def _stage_buffer_cap_bytes() -> int:
    """V1.6.0 (WS4.1): `AV_STAGE_BUFFER_MB` bounds how large a single safetensors layer's
    bytes are held in memory during fused staging before falling back to streaming straight
    to a temp file on disk (`aether_core.stage_safetensors`'s own `buffer_cap_bytes` param) --
    without this, an 8-worker `av add` staging several multi-GB tensors from the same
    checkpoint concurrently could each buffer an entire layer in RAM at once. Default 32 MiB
    per in-flight layer (documented in architecture.md's memory envelope alongside the CDC
    fused path's per-file buffers); invalid/non-numeric values fall back to the default
    rather than raising, matching this project's other env-var parsing convention."""
    from av_engine import perfprofile

    default_mb = perfprofile.profile_value("stage_buffer_mb", 32)
    try:
        mb = int(os.environ.get("AV_STAGE_BUFFER_MB", str(default_mb)).strip())
        if mb <= 0:
            return default_mb * 1024 * 1024
        return mb * 1024 * 1024
    except ValueError:
        return default_mb * 1024 * 1024
