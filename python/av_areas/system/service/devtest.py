"""Which of av's own test files a run takes: by kind, by what changed, or by what mentions a module."""
from __future__ import annotations

import re
import subprocess

META_TESTS = ("test_docs_links.py", "test_docs_facts.py", "test_docs_commands.py", "test_module_has_test.py", "test_verification_matrix.py",
               "test_build_docs.py", "test_badge_scripts.py", "test_readme_badges.py", "test_ci_map.py", "test_ci_policy.py",
               "test_contract_matrix.py", "test_mutation_baseline.py")


def git_lines(source_root, *args: str) -> list[str]:
    try:
        out = subprocess.run(["git", *args], cwd=source_root, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    return [ln for ln in out.stdout.splitlines() if ln.strip()] if out.returncode == 0 else []


def changed_files(source_root) -> list[str]:
    """Paths changed vs HEAD, including untracked files, as repo-relative posix paths."""
    changed = set(git_lines(source_root, "diff", "--name-only", "HEAD"))
    changed |= set(git_lines(source_root, "ls-files", "--others", "--exclude-standard"))
    return sorted(changed)


def tests_mentioning(source_root, modules: list[str]) -> list[str]:
    """Test files whose text mentions any of MODULES (a dotted/bare module name or file stem)."""
    names = {m.rsplit(".", 1)[-1] if m.endswith(".py") else m for m in modules}
    pats = [re.compile(r"\b" + re.escape(n) + r"\b") for n in names if n]
    hits = []
    for path in sorted((source_root / "tests").glob("test_*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if any(p.search(text) for p in pats):
            hits.append(path.relative_to(source_root).as_posix())
    return hits


def select_tests(source_root, formal: bool, meta: bool, properties: bool, impacted: bool, only_new: bool,
                  paths: tuple[str, ...]) -> list[str] | None:
    """None = no selection flag was given (run everything); otherwise the pytest path arguments."""
    if not (formal or meta or properties or impacted or only_new or paths):
        return None
    tests = source_root / "tests"
    chosen: set[str] = set(paths)
    if formal:
        chosen |= {p.relative_to(source_root).as_posix() for p in tests.glob("test_formal_*.py")}
    if meta:
        chosen |= {f"tests/{n}" for n in META_TESTS if (tests / n).is_file()}
    if properties:
        chosen |= {p.relative_to(source_root).as_posix() for p in tests.glob("test_properties_*.py")}
        chosen |= {p.relative_to(source_root).as_posix() for p in tests.glob("test_formal_properties_*.py")}
    if impacted or only_new:
        changed = changed_files(source_root)
        chosen |= {c for c in changed if c.startswith("tests/") and c.rsplit("/", 1)[-1].startswith("test_") and c.endswith(".py")}
        if impacted:
            modules = [c.rsplit("/", 1)[-1][:-3] for c in changed if c.startswith("python/") and c.endswith(".py")
                       and not c.endswith("__init__.py")]
            chosen |= set(tests_mentioning(source_root, modules))
    return sorted(c for c in chosen if (source_root / c).exists())
