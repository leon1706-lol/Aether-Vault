"""Part of the registry server: limits."""


import os


# --- Request size guards for push_commit (reject hostile/oversized payloads early) ---
def _env_cap(name: str, default: int, hard_max: int) -> int:
    """An operator-tunable cap: `name` from the environment, never above `hard_max` (a typo must not disable the guard)
    and never below 1. A non-integer value fails startup loudly."""
    raw = os.environ.get(name, "").strip()
    return default if not raw else max(1, min(int(raw), hard_max))


MAX_TREE_ENTRIES = _env_cap("AV_MAX_TREE_ENTRIES", 100_000, 1_000_000)
MAX_METRICS = _env_cap("AV_MAX_METRICS", 1_000, 10_000)
MAX_TAGS = _env_cap("AV_MAX_TAGS", 200, 1_000)
MAX_MESSAGE_LEN = _env_cap("AV_MAX_MESSAGE_CHARS", 20_000, 200_000)
MAX_TAG_LEN = 200
# Bounds on what a pushed commit may carry; checked before any recursion or database work.
MAX_PATH_LEN = _env_cap("AV_MAX_PATH_LEN", 4096, 32_768)
MAX_PATH_DEPTH = _env_cap("AV_MAX_PATH_DEPTH", 64, 512)
MAX_COMPONENT_LEN = _env_cap("AV_MAX_COMPONENT_LEN", 255, 4096)
MAX_COMMIT_BODY_BYTES = _env_cap("AV_MAX_COMMIT_BODY_BYTES", 128 * 1024 * 1024, 2 * 1024 ** 3)
MAX_PIECES = _env_cap("AV_MAX_PIECES", 200_000, 2_000_000)  # layers or chunks of one file
MAX_JSON_DEPTH = 8
# On by default: the registry recomputes a pushed commit's hash. Off only for diagnostics and the legacy test suite.
VERIFY_COMMIT_HASH = os.environ.get("AV_VERIFY_COMMIT_HASH", "1") != "0"

# Object upload cap in bytes (V1.6.3); 0 = unlimited (the default -- model shards are
# routinely multi-GB). Enforced against Content-Length when present AND while streaming,
# so a chunked body without a length can't bypass it. Uploads already stream to disk in
# 4 MiB pieces (storage.store_object), so this bounds disk, not RAM.
MAX_UPLOAD_BYTES = int(os.environ.get("AV_MAX_UPLOAD_BYTES", "0") or "0")
