"""av math (V1.8.0): Lean 4 project inventory/diff/build and SymPy equivalence checks. Both verbs
double as `av eval` adapters via --adapter (raw JSON on stdin and stdout, non-zero exit = failed
scoring), e.g. `av eval adapter add lean --command "av math lean --adapter"`."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import click

from av_engine.objects import read_committed_to_temp

from .core import current_output_mode, emit_json, ensure_repo, fail


def _science(call):
    from .sci.formats import SciError

    try:
        return call()
    except SciError as error:
        fail(None, "validation", str(error))
    except OSError as error:
        fail(None, "validation", str(error))


def _adapter_input() -> dict:
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        fail(None, "validation", "adapter input is not valid JSON")
    if not isinstance(payload, dict):
        fail(None, "validation", "adapter input must be a JSON object")
    return payload


@click.group()
def math() -> None:
    """Mathematics research: Lean 4 projects and symbolic equivalence."""


# --- lean ---------------------------------------------------------------------------------------

def committed_inventory(repo_root, directory, ref: str) -> dict:
    """Inventory of DIRECTORY's .lean files as they were at REF (reassembled by the one restore path)."""
    from av_engine.refs import resolve_commit

    from .domains import maths

    commit = resolve_commit(repo_root, ref)
    if commit is None:
        fail(None, "validation", f"unknown ref or commit: {ref}")
    rel_dir = str(directory.resolve().relative_to(repo_root.resolve())).replace(os.sep, "/")
    prefix = "" if rel_dir == "." else rel_dir + "/"
    temp = Path(tempfile.mkdtemp(prefix="av-lean-"))
    try:
        for rel, entry in (commit.get("tree") or {}).items():
            if rel.startswith(prefix) and rel.endswith(".lean"):
                read_committed_to_temp(repo_root, rel, entry, temp / "tree")
        old_root = temp / "tree" / prefix.rstrip("/")
        files = maths.inventory(old_root)["files"] if old_root.is_dir() else []
        return maths._totals({"root": f"{ref}:{prefix}", "files": files})
    finally:
        shutil.rmtree(temp, ignore_errors=True)


@math.command("lean")
@click.argument("directory", required=False, type=click.Path(exists=True, file_okay=False))
@click.option("--build/--no-build", "build", default=None, help="Run `lake build` (or `lean` per file). Default: build when a toolchain is installed; --build requires one.")
@click.option("--diff", "diff_ref", default=None, metavar="REF", help="Theorem-level diff against the committed project at REF.")
@click.option("--timeout", type=int, default=600, show_default=True, help="Build timeout in seconds.")
@click.option("--adapter", is_flag=True, help="Eval adapter mode: read {\"dir\": ..., \"build\": ...} on stdin, print {\"score\": ...} on stdout.")
def math_lean(directory: str | None, build: bool | None, diff_ref: str | None, timeout: int, adapter: bool) -> None:
    """Inventory a Lean 4 project: theorems, defs, axioms, sorry/admit counts, build status."""
    from .domains import maths

    if adapter:
        payload = _adapter_input()
        directory = payload.get("dir") or directory
        build = {"auto": None, "true": True, "false": False}.get(str(payload.get("build", "auto")).lower(), None)
        timeout = int(payload.get("timeout", timeout))
    if not directory:
        fail(None, "validation", "give the Lean project DIRECTORY")
    root = Path(directory).resolve()
    inv = _science(lambda: maths.inventory(root))
    result = {"directory": str(root), "totals": inv["totals"], "axioms": inv["axioms"], "files": inv["files"]}
    result["build"] = {"status": "skipped"} if build is False else _science(lambda: maths.lean_build(root, timeout=timeout, required=build is True))
    result["score"] = maths.lean_score(inv, result["build"])
    if diff_ref:
        repo_root = ensure_repo()
        try:
            root.relative_to(repo_root.resolve())
        except ValueError:
            fail(None, "validation", "--diff needs the project inside the repository")
        result["diff"] = maths.diff_inventories(committed_inventory(repo_root, root, diff_ref), inv)
    if adapter:
        click.echo(json.dumps({k: result[k] for k in ("score", "totals", "build", "axioms")} | ({"diff": result["diff"]} if "diff" in result else {})))
        return
    broken = result["build"]["status"] in ("failed", "timeout")
    if broken:
        fail(None, "validation", f"lean build {result['build']['status']}: {result['build'].get('tail', result['build'].get('detail', ''))[-300:]}", data=result)
    if current_output_mode() == "json":
        emit_json(None, "math lean", data=result)
        return
    t = inv["totals"]
    click.secho(f"{root.name}: {t['files']} file(s), {t['theorems']} theorem(s), {t['defs']} def(s), {t['axioms']} axiom(s), "
                f"{t['sorry']} sorry in {t['theorems_with_sorry']} theorem(s); build {result['build']['status']}", bold=True)
    for axiom in inv["axioms"]:
        click.secho(f"  axiom {axiom['name']}  ({axiom['file']})", fg="yellow")
    if diff_ref:
        d = result["diff"]
        click.echo(f"  vs {diff_ref}: +{len(d['added'])} -{len(d['removed'])} ~{len(d['changed'])}; newly sorry: {len(d['newly_sorry'])}, "
                   f"sorry resolved: {len(d['sorry_resolved'])}")
        for name in d["newly_sorry"]:
            click.secho(f"    newly sorry: {name}", fg="red")


# --- sympy --------------------------------------------------------------------------------------

@math.command("sympy")
@click.argument("expr_a", required=False)
@click.argument("expr_b", required=False)
@click.option("--symbols", default=None, help="Comma-separated symbol names (default: inferred).")
@click.option("--assume", type=click.Choice(["positive", "real", "integer", "nonnegative"]), default=None, help="Assumption applied to every symbol.")
@click.option("--numeric-samples", "samples", type=int, default=20, show_default=True, help="Seeded random points tried when simplify cannot decide.")
@click.option("--timeout", type=float, default=10.0, show_default=True, help="Seconds simplify may take per pair.")
@click.option("--file", "pairs_file", type=click.Path(exists=True, dir_okay=False), default=None, help="JSONL of {\"a\":..., \"b\":..., \"id\":...} pairs.")
@click.option("--adapter", is_flag=True, help="Eval adapter mode: JSON {\"pairs\": [...]} on stdin, {\"score\": ...} on stdout.")
def math_sympy(expr_a: str | None, expr_b: str | None, symbols: str | None, assume: str | None, samples: int,
               timeout: float, pairs_file: str | None, adapter: bool) -> None:
    """Are EXPR_A and EXPR_B the same expression? True/false/unknown, with the method that decided it."""
    from .domains import maths

    declared = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else []
    pairs: list[dict] = []
    if adapter:
        payload = _adapter_input()
        declared = payload.get("symbols") or declared
        assume = payload.get("assume") or assume
        samples = int(payload.get("samples", samples))
        pairs = payload["pairs"] if isinstance(payload.get("pairs"), list) else [payload] if "a" in payload else []
        if not pairs:
            fail(None, "validation", "adapter input needs 'pairs': [{\"a\":..., \"b\":...}] or top-level a and b")
    elif pairs_file:
        for number, line in enumerate(Path(pairs_file).read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                try:
                    pairs.append(json.loads(line))
                except ValueError:
                    fail(None, "validation", f"{pairs_file}:{number} is not valid JSON")
    elif expr_a is not None and expr_b is not None:
        pairs = [{"a": expr_a, "b": expr_b}]
    else:
        fail(None, "validation", "give EXPR_A and EXPR_B, or --file pairs.jsonl")

    results = []
    for index, pair in enumerate(pairs):
        if not isinstance(pair, dict) or "a" not in pair or "b" not in pair:
            fail(None, "validation", f"pair {index} needs 'a' and 'b'")
        try:
            outcome = maths.equivalent(str(pair["a"]), str(pair["b"]), symbols=declared, assume=assume, samples=samples, timeout=timeout)
        except Exception as error:  # a bad expression is one pair's error, never the whole run's
            from .sci.formats import MissingExtra, SciError

            if isinstance(error, MissingExtra):
                fail(None, "validation", str(error))
            if not isinstance(error, SciError):
                raise
            outcome = {"equivalent": None, "method": "error", "error": str(error)}
        results.append({"id": pair.get("id", index), **outcome})
    proved = sum(1 for r in results if r["equivalent"] is True)
    summary = {"score": proved / len(results), "equivalent": proved, "different": sum(1 for r in results if r["equivalent"] is False),
               "unknown": sum(1 for r in results if r["equivalent"] is None), "results": results}
    if adapter:
        click.echo(json.dumps(summary))
        return
    if len(results) == 1:
        if results[0]["method"] == "error":
            fail(None, "validation", results[0]["error"])    # one explicit pair that cannot be checked is a usage error
        summary = {**results[0], "pairs": 1}
    if current_output_mode() == "json":
        emit_json(None, "math sympy", data=summary)
        return
    for row in results:
        verdict = {True: "equivalent", False: "different", None: "unknown"}[row["equivalent"]]
        click.echo(f"  {row['id']}: {verdict} ({row['method']})" + (f" — {row['error']}" if row.get("error") else ""))
