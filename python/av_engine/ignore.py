"""Which working files AV sees: `.avignore`, `.gitignore` and the walk."""
from __future__ import annotations

import fnmatch
import functools
import os
import re as _re
from pathlib import Path

from .repo import find_repo_root

from . import observe


# Directories that must never be walked when collecting working-tree files.
# NOTE: matched per *path component* — a substring test (e.g. `".av" in root`) would
# wrongly skip legitimate folders like `data.average`, and failing to prune means
# os.walk descends into `.av/objects` (potentially tens of thousands of CAS shards)
# on every `add`/`status`.
_IGNORED_DIRS = {".av", ".git", "__pycache__"}


# V1.5.0: sane built-in defaults for the directories that show up in nearly every real ML
# repo but were never in _IGNORED_DIRS -- their absence here (not a competitor's algorithm)
# is what made `av status`/`av add .` walk an entire virtualenv or node_modules tree on
# every invocation. Distinct from _IGNORED_DIRS above: these are a documented, opt-out-able
# convenience default, not a hard repo-format invariant. Set AV_NO_DEFAULT_IGNORES=1 to track
# one of these directories anyway -- `.avignore` has no negation mechanism (deliberately, see
# load_avignore_patterns()'s docstring), so there is no per-directory override for this list.
_DEFAULT_IGNORED_DIR_NAMES = frozenset({
    "venv", ".venv", "env", "node_modules", "build", "dist", ".tox", ".nox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".eggs", "site-packages",
    ".ipynb_checkpoints",
})


def _default_ignores_enabled() -> bool:
    return os.environ.get("AV_NO_DEFAULT_IGNORES", "").strip().lower() not in ("1", "true", "yes")


def read_ignore_lines(path: Path) -> list[str]:
    """Lines of an ignore file as an editor or PowerShell may have written it: a UTF-8 BOM,
    UTF-16 (PowerShell 5.1's `>`), or stray non-UTF-8 bytes must not hide or crash a rule."""
    import codecs

    try:
        raw = path.read_bytes()
    except OSError:
        return []
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return text.splitlines()


def _strip_ignore_trailing_spaces(line: str) -> str:
    """Git ignores trailing spaces unless the last one is escaped with a backslash."""
    while line.endswith(" ") and not line.endswith("\\ "):
        line = line[:-1]
    return line.replace("\\ ", " ")


@functools.lru_cache(maxsize=4096)
def _compiled_glob(pattern: str):
    return _re.compile(fnmatch.translate(os.path.normcase(pattern))).match


_normcase = functools.lru_cache(maxsize=65536)(os.path.normcase)


def _fn_match(name: str, pattern: str) -> bool:
    """`fnmatch.fnmatch` with its pattern and `normcase` cached: a status walk makes hundreds
    of thousands of these calls."""
    return _compiled_glob(pattern)(_normcase(name)) is not None


def load_avignore_patterns(repo_root: Path) -> list[str]:
    """Reads `.avignore` from the repo root, if present.

    Gitignore-*lite*, not full gitignore semantics: plain glob patterns, one per line, `#`
    comments and blank lines skipped, matched via `fnmatch` against a path's filename or any of
    its path components. Deliberately doesn't implement negation (`!pattern`), anchoring
    (`/pattern`), or `**` double-glob — covers the stated use case (`venv`, `node_modules`,
    `*.log`) without the edge cases of a full gitignore parser.
    """
    patterns = []
    for line in read_ignore_lines(repo_root / ".avignore"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(line.rstrip("/"))
    return patterns


@functools.lru_cache(maxsize=64)
def _any_glob(patterns: tuple[str, ...]):
    """One test for "does the name match any of these": one expression is several times faster than a loop."""
    if not patterns:
        return lambda name: False
    match = _re.compile("|".join(fnmatch.translate(os.path.normcase(p)) for p in patterns)).match
    return lambda name: match(_normcase(name)) is not None


def _matches_avignore(name: str, patterns: list[str]) -> bool:
    return _any_glob(tuple(patterns))(name)


class _GitignoreRule:
    """One parsed `.gitignore` line. `anchored` = pattern contained a `/` before its last
    character (git: match only from the `.gitignore`'s own directory down, not at any
    depth). `dir_only` = pattern ended in `/` (only matches directories)."""

    __slots__ = ("pattern", "negate", "dir_only", "anchored", "segments")

    def __init__(self, pattern: str, negate: bool, dir_only: bool, anchored: bool):
        self.pattern = pattern
        self.negate = negate
        self.dir_only = dir_only
        self.anchored = anchored
        self.segments = pattern.split("/")


def _glob_segments_match(pattern: list[str], path: list[str]) -> bool:
    """`*`/`?` stay inside one path segment; `**` spans any number of them. A trailing `**`
    needs at least one segment left (git: `a/**` matches what is inside `a`, not `a` itself)."""
    if not pattern:
        return not path
    head = pattern[0]
    if head == "**":
        if len(pattern) == 1:
            return bool(path)
        return any(_glob_segments_match(pattern[1:], path[i:]) for i in range(len(path) + 1))
    return bool(path) and _fn_match(path[0], head) and _glob_segments_match(pattern[1:], path[1:])


def _parse_gitignore_lines(lines: list[str]) -> list[_GitignoreRule]:
    """Real (if partial) gitignore semantics: `#` comments, blank lines, `!` negation,
    leading-`/` anchoring, trailing-`/` directory-only, `**`. Escaped `\\#`/`\\!` are not
    implemented -- documented gap, same spirit as `.avignore`'s own "gitignore-lite" scope
    note. A pattern's own directory component (if any, e.g. `build/output`) is matched
    against the full relative path; a bare name (e.g. `*.log`) matches at any depth, exactly
    like real git.
    """
    rules: list[_GitignoreRule] = []
    for raw in lines:
        line = _strip_ignore_trailing_spaces(raw.rstrip("\n").rstrip("\r"))
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        negate = line.startswith("!")
        if negate:
            line = line[1:]
        dir_only = line.endswith("/") and not line.endswith("\\/")
        if dir_only:
            line = line[:-1]
        if not line:
            continue
        anchored = "/" in line[:-1] or line.startswith("/")
        line = line.lstrip("/")
        if not line:
            continue
        rules.append(_GitignoreRule(line, negate, dir_only, anchored))
    return rules


def load_gitignore_rules(repo_root: Path) -> list[_GitignoreRule]:
    """Reads the repo-root `.gitignore`, if present. Nested per-directory `.gitignore`
    files (real git supports one per subdirectory) are out of scope here -- a single
    root-level file covers the overwhelming majority of real repos and keeps this a
    bounded, testable piece of surface rather than a full gitignore engine."""
    return _parse_gitignore_lines(read_ignore_lines(repo_root / ".gitignore"))


def _gitignore_rule_matches(rule: _GitignoreRule, rel_posix: str, name: str, is_dir: bool) -> bool:
    if rule.dir_only and not is_dir:
        return False
    if rule.anchored:
        # Not fnmatch on the whole path: its `*` crosses `/`, so `ml/*.pkl` would also ignore
        # `ml/versions/x/scaler.pkl`, silently dropping it from a commit.
        return _glob_segments_match(rule.segments, rel_posix.split("/"))
    return _fn_match(name, rule.pattern)


def _is_gitignored(rel_posix: str, name: str, is_dir: bool, rules: list[_GitignoreRule]) -> bool:
    """Last matching rule wins (real git semantics) -- a later `!pattern` can un-ignore
    something an earlier broader pattern caught."""
    ignored = False
    for rule in rules:
        if _gitignore_rule_matches(rule, rel_posix, name, is_dir):
            ignored = not rule.negate
    return ignored


def _gitignore_check(rules: list[_GitignoreRule]):
    """`_is_gitignored` for these rules, with a short cut: a name that no unanchored pattern matches only has to be
    held against the anchored ones."""
    anchored = [rule for rule in rules if rule.anchored]
    named = _any_glob(tuple(rule.pattern for rule in rules if not rule.anchored))
    return lambda rel_posix, name, is_dir: _is_gitignored(rel_posix, name, is_dir, rules if named(name) else anchored)


def iter_working_files(root: Path, repo_root: Path | None = None):
    """Yield every working-tree file path under `root`, skipping ignored dirs/noise,
    anything matching a `.avignore` pattern or the repo's `.gitignore`, and (V1.5.0) a
    built-in default ignore list of common heavy directories (`venv`, `node_modules`, ...) --
    see `_DEFAULT_IGNORED_DIR_NAMES` and `AV_NO_DEFAULT_IGNORES`.

    Prunes ignored/ignored-by-pattern directories in-place so the CAS object store (and e.g. a
    `.avignore`'d `venv/`) is never traversed in the first place, not just filtered after a full
    walk.

    `repo_root`, if given, is used AS-IS instead of `find_repo_root() or root`. Every real
    CLI call site omits it (its own CWD is already inside the target repo, so the default
    resolution is correct and this is a no-op for them) -- it exists for callers that walk a
    directory unrelated to the *process's* CWD, most notably `speedcheck.py`'s synthetic
    benchmarks: without it, `find_repo_root()` walks up from wherever the benchmark happens
    to be invoked FROM (e.g. this very checkout) rather than the disposable fixture
    directory actually being measured, and picks up THAT real project's own `.gitignore` by
    accident -- a genuine, confirmed measurement bug (Probleme.md), not a real regression in
    this function's own algorithm: profiled at ~130ms for 2000 files once isolated correctly
    (well under budget), vs. ~900ms when a real multi-hundred-line `.gitignore` from an
    unrelated ancestor directory gets accidentally walked into the comparison for every file.
    """
    for dpath, _, name in _walk_working(root, repo_root):
        yield dpath / name


def _walk_working(root: Path, repo_root: Path | None = None):
    """`iter_working_files` as (folder, folder's path below `root` with a trailing slash, file name): status compares
    names as text, which is several times faster than taking every `Path` apart again."""
    repo_root = repo_root if repo_root is not None else (find_repo_root() or root)
    avignore_patterns = load_avignore_patterns(repo_root)
    gitignore_rules = load_gitignore_rules(repo_root)
    default_ignores = _default_ignores_enabled()

    # `root` isn't always under repo_root (a caller can pass an unrelated path): gitignore matching is then skipped
    # (.avignore and the default folders only ever look at the bare name).
    try:
        below = root.relative_to(repo_root).as_posix()
        below = "" if below == "." else below + "/"
    except ValueError:
        below, gitignore_rules = "", []
    skip = len(os.path.join(str(root), ""))
    avignored = _any_glob(tuple(avignore_patterns))
    gitignored = _gitignore_check(gitignore_rules) if gitignore_rules else None

    for dirpath, dirnames, files in os.walk(root):
        dpath = Path(dirpath)
        folder = dirpath[skip:].replace(os.sep, "/")
        folder = folder + "/" if folder else ""
        if observe.observer is not None:  # the full listing, before anything is filtered out
            observe.observer.folder(dpath, dirnames, files)
        kept_dirnames = []
        for d in dirnames:
            if d in _IGNORED_DIRS:
                continue
            if default_ignores and d in _DEFAULT_IGNORED_DIR_NAMES:
                continue
            if avignored(d):
                continue
            if gitignored and gitignored(below + folder + d, d, True):
                continue
            kept_dirnames.append(d)
        # Sorted, not insertion order -- os.walk's own order is filesystem-dependent (NTFS
        # and ext4 don't agree), which made `.av/index` key order vary by machine even
        # before V1.5.0's threading work. Sorting here (both the walk's own descent order
        # via dirnames[:], and the yielded file order) is what makes the "same repo ->
        # byte-identical index/commit hash, any machine, any thread count" guarantee real
        # rather than incidental -- see tests/test_threads_determinism.py.
        dirnames[:] = sorted(kept_dirnames)
        for f in sorted(files):
            if f.endswith(".pyc") or f.endswith(".av-pointer"):
                continue
            if avignored(f):
                continue
            if gitignored and gitignored(below + folder + f, f, False):
                continue
            yield dpath, folder, f


def visible_working_file(repo_root: Path):
    """A predicate `rel_posix -> bool` giving the verdict `iter_working_files` would reach for that one file, applying
    the same ignore rules to every directory on the way down and then the file name."""
    avignore_patterns = load_avignore_patterns(repo_root)
    gitignore_rules = load_gitignore_rules(repo_root)
    default_ignores = _default_ignores_enabled()

    def visible(rel: str, is_dir: bool = False) -> bool:
        parts = rel.split("/")
        for i, part in enumerate(parts if is_dir else parts[:-1]):
            if part in _IGNORED_DIRS or (default_ignores and part in _DEFAULT_IGNORED_DIR_NAMES):
                return False
            if _matches_avignore(part, avignore_patterns):
                return False
            if gitignore_rules and _is_gitignored("/".join(parts[:i + 1]), part, True, gitignore_rules):
                return False
        if is_dir:
            return True
        name = parts[-1]
        if name.endswith(".pyc") or name.endswith(".av-pointer") or _matches_avignore(name, avignore_patterns):
            return False
        return not (gitignore_rules and _is_gitignored(rel, name, False, gitignore_rules))

    return visible
