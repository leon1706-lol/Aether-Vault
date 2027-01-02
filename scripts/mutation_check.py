"""A small mutation check for the safety, policy, merge and ignore modules (V1.9.0).

A test suite that passes proves little if it would also pass with the code broken. This changes one thing at a time in a module (a comparison flipped, `and` swapped for `or`, a `not` removed,
a constant moved by one, `+` swapped for `-`), runs that module's tests, and counts a change the tests did not notice as a survivor. A survivor in a safety or admission path needs a test that
kills it, or a written reason it changes nothing (an equivalent mutant). It samples a fixed number of sites per file with a fixed seed, so a run is repeatable.

It mutates a temporary copy of the checkout, never the real files: a killed run cannot leave a changed module behind. The copy holds the
tracked and untracked (not ignored) files plus the compiled C++ module.

    python scripts/mutation_check.py --out development/mutation-report.json [--max-per-file 40] [--only python/av_engine/merge.py]
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TARGETS: dict[str, tuple[str, ...]] = {
    "python/av_engine/merge.py": ("tests/test_merge.py", "tests/test_properties_merge.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_merge.py", "tests/test_formal_differential_merge_base.py"),
    "python/av_areas/evaluation/rules.py": ("tests/test_boundaries_gates.py", "tests/test_policy_pack.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_policy_gate.py",
                                           "tests/test_plan_budget.py", "tests/test_formal_differential_budget.py"),
    "python/av_core/freeze_gate.py": ("tests/test_boundaries_gates.py", "tests/test_freeze.py", "tests/test_formal_differential_freeze_gate.py"),
    "python/av_core/review_gate.py": ("tests/test_boundaries_gates.py", "tests/test_review.py", "tests/test_formal_differential_review_gate.py"),
    "python/av_server/authz.py": ("tests/test_authz_refnames.py", "tests/test_properties_core.py", "tests/test_scopes.py", "tests/test_tenancy_coverage.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_authorize.py"),
    "python/av_core/refnames.py": ("tests/test_authz_refnames.py", "tests/test_properties_core.py", "tests/test_tags_revisions.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_ref_names.py"),
    "python/av_engine/revparse.py": ("tests/test_properties_core.py", "tests/test_tags_revisions.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_rev_parse.py"),
    "python/av_server/rate_limit.py": ("tests/test_rate_limit.py", "tests/test_boundaries_server.py", "tests/test_formal_differential_rate_limit.py"),
    "python/av_server/gc_mark.py": ("tests/test_gc_mark.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_gc_mark.py"),
    "python/av_core/relpath.py": ("tests/test_audit_paths.py", "tests/test_audit_commit_integrity.py", "tests/test_formal_differential_path_safe.py",
                                  "tests/test_formal_differential_import.py"),
    "python/av_engine/pathsafe.py": ("tests/test_audit_paths.py",),
    "python/av_engine/casobj.py": ("tests/test_audit_cas.py", "tests/test_casobj.py"),
    "python/av_core/canonical.py": ("tests/test_audit_cas.py", "tests/test_casobj.py", "tests/test_formal_differential_cas_object.py"),
    "python/av_areas/sandbox/service/ids.py": ("tests/test_audit_sandbox.py",),
    "python/av_areas/sandbox/service/replay_policy.py": ("tests/test_audit_sandbox.py",),
    "python/av_core/signing.py": ("tests/test_signing.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_signing_canonical.py",
                                   "tests/test_audit_cas.py", "tests/test_casobj.py", "tests/test_formal_differential_cas_object.py"),
    "python/av_core/audit_chain.py": ("tests/test_audit_coverage.py", "tests/test_fuzz_targets.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_audit_chain.py"),
    "python/av_areas/governance/rules.py": ("tests/test_audit_coverage.py", "tests/test_fuzz_targets.py", "tests/test_boundaries_security.py", "tests/test_formal_differential_audit_chain.py"),
    "python/av_server/plan_rules.py": ("tests/test_plan_pricing.py", "tests/test_formal_differential_plans.py"),
    "python/av_core/pricing.py": ("tests/test_plan_pricing.py",),
    "python/av_core/license_check.py": ("tests/test_license_check.py",),
    "python/av_areas/accounts/server/licenses.py": ("tests/test_boundaries_money.py", "tests/test_licenses.py"),
    "python/av_areas/accounts/server/trials.py": ("tests/test_boundaries_money.py", "tests/test_trial_and_jobs.py"),
    "python/av_areas/accounts/server/billing/service.py": ("tests/test_boundaries_money.py", "tests/test_billing.py", "tests/test_gap_billing.py"),
    **{f"python/av_areas/accounts/server/accounts/{part}.py": ("tests/test_boundaries_money.py", "tests/test_accounts.py", "tests/test_gap_accounts_server.py")
       for part in ("base", "registration", "signin", "teams", "data")},
    "python/av_engine/ignore.py": ("tests/test_ignore_rules.py", "tests/test_formal_differential_ignore_rules.py"),
    "python/av_integrations/rules/organisation.py": ("tests/test_formal_differential_migration_center.py",),
    "python/av_server/holds_rules.py": ("tests/test_formal_differential_legal_hold.py",),
    "python/av_server/workload_rules.py": ("tests/test_formal_differential_driver.py", "tests/driver/formal"),
    "python/av_sdk/storage.py": ("tests/test_formal_differential_driver.py", "tests/driver/core/test_storage_contract.py"),
    **{f"packaging/aether-vault-driver/av_driver/rules/{name}.py": ("tests/test_formal_differential_driver.py", "tests/driver/formal")
       for name in ("readplan", "hydration", "names", "lifecycle", "ipcauth", "config", "capability", "retry", "connections", "bandwidth", "admission", "coalesce", "eviction", "grants", "blocks", "verifylevel", "cacheindex", "protect", "hotcopy", "readahead", "mountstate", "overlay", "ovjournal", "gguflayout", "tensorview", "tune", "cpuplan", "history", "receipt", "checkpoint", "replay", "restorepoint", "safemode", "repair", "ring", "gpubatch", "swap", "save", "share", "layouts", "urls", "guarantee", "difftree", "provenance", "hints", "agents", "archive", "seal", "policy", "pairing", "peer", "fabric", "writeback", "lake", "kernelpath", "lazyblocks", "refresh", "fastpath", "leftovers", "mountindex", "trace", "window", "handover")},
    **{f"python/av_integrations/rules/{name}.py": ("tests/test_formal_differential_import.py", "tests/integrations/test_rules_history.py")
       for name in ("history", "refnames", "plugins", "journal", "compose", "health", "order", "sync")},
    "python/av_integrations/rules/manifest.py": ("tests/test_formal_differential_migration_certificate.py", "tests/migration/test_certificate.py"),
    "python/av_engine/quiet_rules.py": ("tests/test_formal_differential_driver.py", "tests/driver/formal"),
}
# only the ignore-rule functions of the walk are in scope.
ONLY_FUNCTIONS: dict[str, frozenset[str]] = {
    "python/av_engine/ignore.py": frozenset({"_strip_ignore_trailing_spaces", "_fn_match", "_glob_segments_match", "_parse_gitignore_lines",
                                        "_gitignore_rule_matches", "_is_gitignored", "_matches_avignore"}),
    "python/av_sdk/storage.py": frozenset({"cover_problem"}),
}
COMPARE = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
ARITHMETIC = {ast.Add: ast.Sub, ast.Sub: ast.Add}
BOOLEAN = {ast.And: ast.Or, ast.Or: ast.And}


@dataclass(frozen=True)
class Site:
    index: int  # position among the tree's nodes in ast.walk order
    line: int
    kind: str


def sites(source: str) -> list[Site]:
    """Every place the operators can change something, in a stable order. Docstrings and annotations are left alone."""
    tree = ast.parse(source)
    found: list[Site] = []
    for index, node in enumerate(ast.walk(tree)):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Compare) and any(type(op) in COMPARE for op in node.ops):
            found.append(Site(index, line, "compare"))
        elif isinstance(node, ast.BoolOp):
            found.append(Site(index, line, "boolop"))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            found.append(Site(index, line, "not"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            found.append(Site(index, line, "bool"))
        elif isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool) and node.value not in (0, 1):
            found.append(Site(index, line, "int"))
        elif isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
            found.append(Site(index, line, "arithmetic"))
    return found


def restrict(source: str, found: list[Site], names: frozenset[str]) -> list[Site]:
    """Only the sites inside the named top-level functions."""
    spans = [(n.lineno, n.end_lineno) for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name in names]
    return [site for site in found if any(a <= site.line <= b for a, b in spans)]


def mutate(source: str, site: Site) -> str:
    """The source with one change at `site`."""
    tree = ast.parse(source)
    target = list(ast.walk(tree))[site.index]
    if isinstance(target, ast.Compare):
        target.ops = [COMPARE.get(type(op), type(op))() if position == 0 else op for position, op in enumerate(target.ops)]
    elif isinstance(target, ast.BoolOp):
        target.op = BOOLEAN[type(target.op)]()
    elif isinstance(target, ast.UnaryOp):
        replacement = target.operand
        for parent in ast.walk(tree):
            for name, value in ast.iter_fields(parent):
                if value is target:
                    setattr(parent, name, replacement)
                elif isinstance(value, list):
                    setattr(parent, name, [replacement if item is target else item for item in value])
    elif isinstance(target, ast.Constant):
        target.value = (not target.value) if isinstance(target.value, bool) else target.value + 1
    elif isinstance(target, ast.BinOp):
        target.op = ARITHMETIC[type(target.op)]()
    ast.fix_missing_locations(tree)
    return ast.unparse(tree) + "\n"


def sample(found: list[Site], limit: int, seed: int) -> list[Site]:
    """A fixed sample, in source order, so two runs test the same changes."""
    if len(found) <= limit:
        return list(found)
    rng = random.Random(seed)
    return sorted(rng.sample(found, limit), key=lambda site: site.index)


#: Git-ignored files a test run still needs.
BUILT_FILES = ("python/aether_core*.pyd", "python/aether_core*.so", "python/av_core/_version.py")


def snapshot_files(root: Path) -> list[str]:
    """Relative paths of everything the isolated copy needs."""
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root, capture_output=True, check=True)
    names = {name for name in listed.stdout.decode("utf-8").split("\0") if name}
    for pattern in BUILT_FILES:
        names.update(found.relative_to(root).as_posix() for found in root.glob(pattern))
    return sorted(name for name in names if (root / name).is_file())


@contextlib.contextmanager
def isolated_copy():
    """Points `ROOT` at a throwaway copy of the checkout for the duration of the block."""
    global ROOT
    real = ROOT
    with tempfile.TemporaryDirectory(prefix="av-mutation-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "repo"
        for name in snapshot_files(real):
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(real / name, copy / name)
        ROOT = copy
        try:
            yield copy
        finally:
            ROOT = real


#: a mutant that allocates without end fails here instead of taking the machine down (it took a CI runner with it)
MEMORY = 6 * 1024**3


def limit_memory() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))


#: what the last run that did not pass said: shown when the tests fail without any mutant
failure_output = ""


def run_tests(tests: tuple[str, ...], timeout: float) -> bool:
    """True when the tests pass (the change went unnoticed). A timeout or a crash counts as noticed."""
    global failure_output
    command = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "-p", "no:randomly", "--no-header", *[t for t in tests if (ROOT / t).exists()]]
    # The copy must win over the editable install, which points at the real checkout.
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "python"), str(ROOT / "packaging" / "aether-vault-driver"), str(ROOT / "packaging" / "aether-vault-plugin-sdk")]), "AV_NO_DAEMON": "1"}
    try:
        result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout, check=False,
                                preexec_fn=limit_memory if sys.platform == "linux" else None)
    except subprocess.TimeoutExpired:
        failure_output = f"no result within {timeout:.0f} s"
        return False
    failure_output = "" if result.returncode == 0 else (result.stdout + result.stderr)[-4000:]
    return result.returncode == 0


def check_file(relative: str, tests: tuple[str, ...], *, limit: int, seed: int, timeout: float, emit=print) -> dict:
    path = ROOT / relative
    original = path.read_bytes().decode("utf-8")
    if not run_tests(tests, timeout * 3):
        emit(failure_output)
        return {"file": relative, "error": "the tests do not pass unmutated: nothing to measure"}
    found = sites(original)
    if relative in ONLY_FUNCTIONS:
        found = restrict(original, found, ONLY_FUNCTIONS[relative])
    chosen = sample(found, limit, seed)
    survivors, killed = [], 0
    try:
        stamp = path.stat().st_mtime
        for number, site in enumerate(chosen, 1):
            path.write_text(mutate(original, site), encoding="utf-8", newline="\n")
            # two mutants of one size written within a second would share a cached bytecode file, and the second would be
            # measured as the first; a stamp of its own prevents that
            os.utime(path, (stamp + number, stamp + number))
            if run_tests(tests, timeout):
                survivors.append({"line": site.line, "kind": site.kind})
                emit(f"{relative}:{site.line} {site.kind} survived")
            else:
                killed += 1
    finally:
        path.write_text(original, encoding="utf-8", newline="\n")
    if path.read_bytes().decode("utf-8") != original:
        raise SystemExit(f"{relative} was not restored")
    total = len(chosen)
    return {
        "file": relative, "sites": len(found), "tried": total, "killed": killed, "survived": len(survivors), "kill_rate": (killed / total) if total else None, "survivors": survivors,
        "tests": [t for t in tests if (ROOT / t).exists()],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-per-file", type=int, default=40)
    parser.add_argument("--seed", type=int, default=190)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args(argv)
    started = time.time()
    report = {"seed": args.seed, "max_per_file": args.max_per_file, "files": []}
    with isolated_copy():
        for relative, tests in TARGETS.items():
            if args.only and relative not in args.only:
                continue
            result = check_file(relative, tests, limit=args.max_per_file, seed=args.seed, timeout=args.timeout)
            report["files"].append(result)
            print(json.dumps({key: result.get(key) for key in ("file", "tried", "killed", "survived", "kill_rate", "error")}), flush=True)
    report["seconds"] = round(time.time() - started)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

