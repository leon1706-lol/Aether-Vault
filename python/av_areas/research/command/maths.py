"""av math (V1.8.0): Lean 4 project inventory/diff/build and SymPy equivalence checks. Both verbs
double as `av eval` adapters via --adapter (raw JSON on stdin and stdout, non-zero exit = failed
scoring), e.g. `av eval adapter add lean --command "av math lean --adapter"`."""
import json
import sys
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail

from .. import area, contracts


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

@math.command("lean")
@click.argument("directory", required=False, type=click.Path(exists=True, file_okay=False))
@click.option("--build/--no-build", "build", default=None, help="Run `lake build` (or `lean` per file). Default: build when a toolchain is installed; --build requires one.")
@click.option("--diff", "diff_ref", default=None, metavar="REF", help="Theorem-level diff against the committed project at REF.")
@click.option("--timeout", type=int, default=600, show_default=True, help="Build timeout in seconds.")
@click.option("--adapter", is_flag=True, help="Eval adapter mode: read {\"dir\": ..., \"build\": ...} on stdin, print {\"score\": ...} on stdout.")
def math_lean(directory: str | None, build: bool | None, diff_ref: str | None, timeout: int, adapter: bool) -> None:
    """Inventory a Lean 4 project: theorems, defs, axioms, sorry/admit counts, build status."""
    if adapter:
        payload = _adapter_input()
        directory = payload.get("dir") or directory
        build = {"auto": None, "true": True, "false": False}.get(str(payload.get("build", "auto")).lower(), None)
        timeout = int(payload.get("timeout", timeout))
    if not directory:
        fail(None, "validation", "give the Lean project DIRECTORY")
    result = frame.run(area.LEAN, contracts.LeanProject(directory, build, diff_ref, timeout), repo=ensure_repo)
    if adapter:
        click.echo(json.dumps({k: result[k] for k in ("score", "totals", "build", "axioms")} | ({"diff": result["diff"]} if "diff" in result else {})))
        return
    broken = result["build"]["status"] in ("failed", "timeout")
    if broken:
        fail(None, "validation", f"lean build {result['build']['status']}: {result['build'].get('tail', result['build'].get('detail', ''))[-300:]}", data=result)
    if output.finish("math lean", result):
        return
    t = result["totals"]
    click.secho(f"{Path(result['directory']).name}: {t['files']} file(s), {t['theorems']} theorem(s), {t['defs']} def(s), {t['axioms']} axiom(s), "
                f"{t['sorry']} sorry in {t['theorems_with_sorry']} theorem(s); build {result['build']['status']}", bold=True)
    for axiom in result["axioms"]:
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
    declared = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else []
    pairs: list = []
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

    summary = frame.run(area.EQUIVALENCE, contracts.Equivalence(pairs, declared, assume, samples, timeout))
    if adapter:
        click.echo(json.dumps(summary))
        return
    results = summary["results"]
    if len(results) == 1:
        if results[0]["method"] == "error":
            fail(None, "validation", results[0]["error"])    # one explicit pair that cannot be checked is a usage error
        summary = {**results[0], "pairs": 1}
    if output.finish("math sympy", summary):
        return
    for row in results:
        verdict = {True: "equivalent", False: "different", None: "unknown"}[row["equivalent"]]
        click.echo(f"  {row['id']}: {verdict} ({row['method']})" + (f" — {row['error']}" if row.get("error") else ""))
