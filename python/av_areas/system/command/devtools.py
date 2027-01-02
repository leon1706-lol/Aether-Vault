"""Development-only tooling: av's own test and benchmark suites, run from a source checkout.

`_find_source_root` and `_update_readme_test_badge` are looked up on `av_cli.main` when used, so a test replaces
them there.
"""

import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import click

from av_cli import main as _root
from av_cli.core import emit_json, fail
from av_core.outputmode import current_output_mode
from av_engine import perfprofile
from av_engine.fsutil import module_command
from av_engine.ignore import iter_working_files
from av_engine.repo import load_config

from ..service import readme_sync
from ..service.devtest import META_TESTS as _META_TESTS  # noqa: F401 - the names of 1.16
from ..service.devtest import changed_files as _changed_files  # noqa: F401
from ..service.devtest import git_lines as _git_lines  # noqa: F401
from ..service.devtest import select_tests as _select_tests
from ..service.devtest import tests_mentioning as _tests_mentioning
from ..service.readme_sync import rewrite_test_count_prose as _rewrite_test_count_prose  # noqa: F401
from .prove import prove_cmd  # noqa: F401


def _print_synthetic_speed_check() -> None:
    """`av test --speed` — synthetic, repeatable benchmark of av's own hot paths."""
    from ..service import speedcheck

    with tempfile.TemporaryDirectory(prefix="av-speedcheck-") as tmp:
        probes = speedcheck.run_synthetic_probes(load_config, iter_working_files, Path(tmp))

    click.secho("\n=== Speed check (synthetic fixtures) ===", bold=True, fg="cyan")
    click.echo(f"{'Probe':<40} {'Time':>10} {'Budget':>10}  Status")
    click.echo("-" * 75)
    slow_count = 0
    for label, elapsed_ms, budget_ms in probes:
        if budget_ms is not None and elapsed_ms > budget_ms:
            slow_count += 1
            status, color = "SLOW", "yellow"
        else:
            status, color = "OK", "green"
        budget_str = f"{budget_ms:.0f} ms" if budget_ms is not None else "-"
        click.secho(f"{label:<40} {elapsed_ms:>7.1f} ms {budget_str:>10}  {status}", fg=color)

    if slow_count:
        click.echo(f"\n{slow_count} of {len(probes)} probes exceeded their budget — see python/av_areas/system/service/speedcheck.py to adjust thresholds.")

    av_path = shutil.which("av")
    if av_path is None:
        click.echo("\n(av CLI not found on PATH — skipping end-to-end CLI timing.)")
        return

    with tempfile.TemporaryDirectory(prefix="av-speedcheck-cli-") as tmp:
        cli_probes = speedcheck.run_av_cli_probes(av_path, Path(tmp))

    click.secho("\n=== Speed check (av CLI, end-to-end) ===", bold=True, fg="cyan")
    click.echo(f"{'Probe':<28} {'Time':>10}")
    click.echo("-" * 39)
    for label, elapsed_ms in cli_probes:
        click.echo(f"{label:<28} {elapsed_ms:>7.1f} ms")


def _say(lines: list[str]) -> None:
    for line in lines:
        click.secho(line, fg="cyan")


def _update_readme_test_badge(passed: int, failed: int) -> None:
    """Only after a full, unfiltered `av test` run, or a subset would overwrite the counts with a small total."""
    _say(readme_sync.update_test_counts(_root._find_source_root(), passed, failed))


def _sync_readme_benchmark_table(results: list) -> None:
    _say(readme_sync.sync_perf_ratio(_root._find_source_root(), results))


def _sync_benchmark_displays(results: list) -> None:
    _say(readme_sync.sync_benchmark_tables(_root._find_source_root(), results))


def resolve_test_workers(value: str | None) -> int:
    try:
        return perfprofile.test_workers(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--workers")


@click.command(name="test")
@click.option("-k", "test_filter", default=None, help="Only run tests matching this substring (forwarded to pytest -k).")
@click.option("--cov", is_flag=True, default=False, help="Run with a coverage report (--cov=python --cov-report=term-missing).")
@click.option("--webui", "run_webui", is_flag=True, default=False, help="Also run the webui/ Vitest suite (npm test) after the Python suite.")
@click.option("--speed", "speed", is_flag=True, default=False,
              help="Also run a synthetic speed benchmark of av's hot paths (and the webui/ bench suite, with --webui).")
@click.option("--lowmem", is_flag=True, default=False,
              help="Run one pytest subprocess per test file with a free-RAM floor between them "
                   "(resumable) -- for machines where a single full-suite process gets OOM-killed.")
@click.option("--min-free-mb", type=int, default=350, show_default=True,
              help="With --lowmem: free RAM required before each subprocess starts.")
@click.option("--workers", "workers", default=None, metavar="N|auto",
              help="Run the suite in N parallel pytest-xdist workers (auto = min(physical cores, RAM GB // 2)); "
                   "tests marked `serial` then run alone. Defaults to the active profile's test_workers. "
                   "Not with --lowmem.")
@click.option("--formal", is_flag=True, default=False, help="Only the formal-verification tests (differential, drift, no-sorry, inventory).")
@click.option("--meta", is_flag=True, default=False, help="Only the repo-guard tests (docs links/facts, module-has-test, CI map, badges).")
@click.option("--properties", is_flag=True, default=False, help="Only the property-based (hypothesis) tests.")
@click.option("--impacted", is_flag=True, default=False, help="Only tests that mention a module changed since HEAD (plus changed test files).")
@click.option("--new", "only_new", is_flag=True, default=False, help="Only test files that are new or modified since HEAD.")
@click.option("--where", "where_module", default=None, metavar="MODULE",
              help="Print the test files that mention MODULE (e.g. merge) and exit; runs nothing.")
@click.option("--repeat", "repeat", type=click.IntRange(min=1), default=1, show_default=True,
              help="Run the selection N times, stopping at the first failing run (a flake finder). Never touches the README counts.")
@click.option("--slowest", is_flag=True, default=False, help="Report the 25 slowest tests.")
@click.option("--light-hypothesis", is_flag=True, default=False, help="Run property tests with 25 examples (HYPOTHESIS_PROFILE=light).")
@click.option("--junitxml", "junitxml", type=click.Path(dir_okay=False), default=None, help="Write a JUnit XML report to this path.")
@click.argument("paths", nargs=-1)
def test_cmd(test_filter: str | None, cov: bool, run_webui: bool, speed: bool, lowmem: bool,
             min_free_mb: int, workers: str | None, formal: bool, meta: bool, properties: bool, impacted: bool,
             only_new: bool, where_module: str | None, repeat: int, slowest: bool, light_hypothesis: bool,
             junitxml: str | None, paths: tuple[str, ...]) -> None:
    """(Development only) Run Aether-Vault's own pytest suite from source, and optionally the
    webui/ Vitest suite too.

    Requires an editable/dev install (`pip install -e .[dev]`) — and, for --webui, `npm install`
    already run inside webui/. This is not a tool for inspecting an end user's .av/ repository;
    see `av doctor` for that.
    """
    json_mode = current_output_mode() == "json"
    source_root = _root._find_source_root()
    tests_dir = source_root / "tests"
    if not tests_dir.is_dir():
        if json_mode:
            fail(None, "validation", "av test requires a development install; run from a "
                 "git clone with `pip install -e .[dev]`", command="test")
        click.secho(
            "av test requires a development install; run from a git clone with `pip install -e .[dev]`",
            fg="red",
        )
        sys.exit(1)

    if where_module is not None:
        found = _tests_mentioning(source_root, [where_module])
        if json_mode:
            emit_json(None, "test", data={"module": where_module, "tests": found})
        else:
            click.echo("\n".join(found) if found else f"no test file mentions {where_module!r}")
        return

    selection = _select_tests(source_root, formal, meta, properties, impacted, only_new, paths)
    selected = selection is not None
    if selected and not selection:
        if json_mode:
            emit_json(None, "test", data={"exit_code": 0, "passed": 0, "failed": 0, "webui_exit_code": None, "log": "", "selected": []})
        else:
            click.secho("No tests match that selection.", fg="yellow")
        return

    if lowmem:
        if workers is not None:
            raise click.UsageError("--lowmem and --workers are mutually exclusive: --lowmem is one process per file.")
        _run_lowmem_suite(tests_dir, test_filter, min_free_mb, json_mode, run_webui, speed)
        return  # pragma: no cover - _run_lowmem_suite always ends in sys.exit

    n_workers = resolve_test_workers(workers)
    if n_workers > 1 and importlib.util.find_spec("xdist") is None:
        fail(None, "validation", "--workers needs pytest-xdist: pip install -e .[dev]", command="test")

    args = [sys.executable, "-m", "pytest", *(selection if selected else [str(tests_dir)])]
    # Force color even though stdout is piped -- otherwise pytest auto-detects the pipe
    # and silently drops all colorization.
    args += ["--color=yes"]
    if test_filter:
        args += ["-k", test_filter]
    if cov:
        args += ["--cov=python", "--cov-report=term-missing"]
    if speed:
        args += ["--durations=20"]
    if slowest:
        args += ["--durations=25"]
    if junitxml:
        args += ["--junitxml", junitxml]
    if light_hypothesis:
        os.environ["HYPOTHESIS_PROFILE"] = "light"

    if not json_mode:
        click.secho("=== Python test suite ===", bold=True, fg="cyan")
        click.secho(f"Running Aether-Vault's test suite (pytest {' '.join(args[3:])})...", fg="cyan")
    # Stream pytest's output live while also collecting it, so the final summary can be
    # parsed afterward without a second pytest run. JSON mode streams nothing to stdout
    # (one clean envelope) -- the full text still ends up in data.log.
    output_lines: list[str] = []

    def stream(cmd: list[str]) -> int:
        process = subprocess.Popen(
            cmd, cwd=source_root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
        )
        assert process.stdout is not None
        for line in process.stdout:
            if not json_mode:
                click.echo(line, nl=False)
            output_lines.append(line)
        process.wait()
        return process.returncode

    if n_workers > 1:
        # Parallel pass over everything not marked `serial`, then the serial tests alone (a
        # daemon, a timing gate or a live stack must not share the box with other workers).
        exit_code = stream(args + ["-n", str(n_workers), "--dist", "loadfile", "-m", "not serial"])
        serial_exit = stream(args + ["-m", "serial"])
        # pytest exits 5 when a pass collected nothing (e.g. a -k filter): not a failure.
        exit_code = 0 if exit_code in (0, 5) and serial_exit in (0, 5) else (exit_code if exit_code not in (0, 5) else serial_exit)
    else:
        exit_code = 0
        for attempt in range(repeat):
            if repeat > 1 and not json_mode:
                click.secho(f"--- run {attempt + 1}/{repeat} ---", fg="cyan")
            exit_code = stream(args)
            if exit_code not in (0, 5):
                break

    passed_n = failed_n = None
    if test_filter is None and not selected and repeat == 1:
        # Strip ANSI escapes (forced on above via --color=yes) before parsing — color codes can
        # otherwise sit between a number and "passed"/"failed" and break the regex match.
        captured = re.sub(r"\x1b\[[0-9;]*m", "", "".join(output_lines))
        passed_all = [int(m) for m in re.findall(r"(\d+) passed", captured)]
        failed_all = [int(m) for m in re.findall(r"(\d+) (?:failed|error)", captured)]
        if passed_all:
            passed_n = sum(passed_all)
            failed_n = sum(failed_all)
            _root._update_readme_test_badge(passed_n, failed_n)

    webui_exit = None
    if run_webui:
        webui_dir = source_root / "webui"
        if not webui_dir.is_dir() or not (webui_dir / "package.json").exists():
            msg = ("av test --webui requires a development install with the webui/ source "
                   "present (run from a git clone, not a built wheel).")
            if json_mode:
                fail(None, "validation", msg, command="test")
            click.secho(msg, fg="red")
            sys.exit(1)

        if not json_mode:
            click.secho("\n=== Web UI test suite (webui/) ===", bold=True, fg="cyan")
        # shutil.which, not a bare "npm" argv -- on Windows, subprocess.run(["npm", ...])
        # frequently fails to locate npm.cmd even when it's genuinely on PATH.
        npm_path = shutil.which("npm")
        if npm_path is None:
            msg = ("npm not found on PATH — install Node.js to run the webui/ Vitest suite, "
                   "or omit --webui.")
            if json_mode:
                fail(None, "validation", msg, command="test")
            click.secho(msg, fg="red")
            sys.exit(1)
        # capture_output/text only passed when actually True, so plain text mode's call
        # signature stays the narrower one tests/test_cli.py's mocks expect.
        extra = {"capture_output": True, "text": True} if json_mode else {}
        webui_result = subprocess.run([npm_path, "test"], cwd=webui_dir, **extra)
        webui_exit = webui_result.returncode
        if webui_result.returncode != 0:
            exit_code = webui_result.returncode

        if speed:
            if not json_mode:
                click.secho("\n=== Web UI speed bench (webui/) ===", bold=True, fg="cyan")
            bench_result = subprocess.run([npm_path, "run", "bench"], cwd=webui_dir, **extra)
            if bench_result.returncode != 0:
                exit_code = bench_result.returncode

    if speed and not json_mode:
        _print_synthetic_speed_check()

    if json_mode:
        emit_json(None, "test", data={
            "exit_code": exit_code, "passed": passed_n, "failed": failed_n,
            "webui_exit_code": webui_exit, "log": "".join(output_lines),
        })
        sys.exit(exit_code)

    sys.exit(exit_code)


def _run_lowmem_suite(tests_dir: Path, test_filter: str | None, min_free_mb: int, json_mode: bool,
                      run_webui: bool, speed: bool) -> None:
    """`av test --lowmem`: the same suite, one file per subprocess (see lowmem_tests.py).
    Updates the README badge like a normal unfiltered run does; `--webui`/`--speed` are
    not combined with it (they are separate, already-light steps -- run them without
    --lowmem)."""
    from ..service import lowmem as lowmem_tests

    if run_webui or speed:
        msg = "--lowmem runs the Python suite only; run --webui/--speed in a separate `av test` call."
        if json_mode:
            fail(None, "validation", msg, command="test")
        click.secho(msg, fg="red")
        sys.exit(2)
    lines: list[str] = []

    def echo(line: str) -> None:
        lines.append(line)
        if not json_mode:
            click.echo(line)

    if not json_mode:
        click.secho("=== Python test suite (low-memory mode: one subprocess per file) ===", bold=True, fg="cyan")
    summary = lowmem_tests.run_lowmem(tests_dir, min_free_mb=min_free_mb, k_expr=test_filter, echo=echo)
    if test_filter is None:
        # A resumed run only counted the files it re-ran; writing that total would shrink the README counts.
        if not summary.resumed:
            _root._update_readme_test_badge(summary.passed, summary.failed + summary.errors)
        elif not json_mode:
            click.secho("README test counts left unchanged: this run resumed an earlier one.", fg="yellow")
    exit_code = 0 if summary.ok else 1
    if json_mode:
        emit_json(None, "test", data={
            "exit_code": exit_code, "passed": summary.passed, "failed": summary.failed + summary.errors,
            "webui_exit_code": None, "log": "\n".join(lines),
            "lowmem": {**lowmem_tests.summary_to_dict(summary), "min_free_mb": min_free_mb},
        })
    sys.exit(exit_code)


def _run_benchmark_in_subprocess(name: str, tool_order: list, repeat: int, no_daemon: bool,
                                 min_free_mb: int, json_mode: bool, results_from_json_full):
    """One benchmark in a fresh interpreter (V1.6.3, `--lowmem`): waits for `min_free_mb`
    of free RAM first (up to 60 s), then re-invokes `av benchmark --only NAME
    --dump-results` and reads the dataclasses back. A benchmark that can't start, or whose
    child dies, comes back as a FAILED-cell result with a footnote -- a real row in the
    report, never a silently missing one."""
    from av_engine import sysres
    from benchmarks.tool_runner import BenchmarkResult, Row, ToolStatus

    def failed(note: str):
        return BenchmarkResult(
            name=name, title=name.replace("_", " ").title(), description=f"Not captured: {note}",
            tool_order=list(tool_order),
            rows=[Row(operation="(not run)", values={t: None for t in tool_order},
                      statuses={t: ToolStatus.FAILED for t in tool_order}, unit="ms",
                      notes={"av": note})],
            claim_scope="internal",
        )

    waited = 0.0
    while True:
        free = sysres.available_mb()
        if free is None or free >= min_free_mb:
            break
        if waited >= 60.0:
            return failed(f"skipped: free RAM {free:.0f} MB stayed below --min-free-mb {min_free_mb} for 60s")
        if not json_mode and waited == 0.0:
            click.secho(f"[lowmem] {name}: waiting for {min_free_mb} MB free (have {free:.0f})...", fg="yellow")
        time.sleep(2.0)
        waited += 2.0

    with tempfile.TemporaryDirectory(prefix="av-bench-lowmem-") as tmp:
        dump = Path(tmp) / f"{name}.json"
        args = [*module_command("av_cli.main"), "benchmark", "--only", name, "--repeat", str(repeat),
                "--dump-results", str(dump)]
        for tool in tool_order:
            if tool != "av":
                args += ["--vs", tool]
        if no_daemon:
            args.append("--no-daemon")
        if not json_mode:
            click.secho(f"[lowmem] running {name} in its own process...", fg="cyan")
        run = sysres.run_measured(args, capture_output=json_mode, timeout=3600)
        if run.returncode != 0 or not dump.exists():
            return failed(f"child process exited {run.returncode} without results")
        loaded = results_from_json_full(json.loads(dump.read_text(encoding="utf-8")))
        if not loaded:
            return failed("child process produced no results")
        if not json_mode and run.peak_rss_mb is not None:
            click.echo(f"[lowmem] {name}: child peak RSS {run.peak_rss_mb:.0f} MB")
        return loaded[0]


BENCHMARK_NAMES = [
    "hashing_throughput",
    "safetensors_dedup",
    "commit_push_latency",
    "noop_status_speed",
    "cold_clone",
    "partial_checkpoint_fetch",
    "storage_footprint_curve",
    "concurrent_push",
    "gc_throughput",
]


def _lite_budgets(runs: int, check: bool, venv_path: str | None, save_json_out: str | None, json_mode: bool) -> None:
    from benchmarks import lite

    values = lite.run(runs, Path(venv_path) if venv_path else None)
    budgets = lite.load_budgets()
    over = lite.over_budget(values, budgets)
    result = {"machine": budgets["machine"], "values": values, "budgets": budgets["budgets"], "over_budget": over}
    if save_json_out:
        Path(save_json_out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if check and over:
        fail(None, "validation", "Over budget: " + "; ".join(over), command="benchmark", data=result)
    if json_mode:
        emit_json(None, "benchmark", data=result)
        return
    click.echo(lite.report(values, budgets))
    click.echo(f"Budgets hold on: {budgets['machine']}")


@click.command()
@click.option("--only", "only", multiple=True,
              help=f"Only run these benchmarks by name (repeatable). Default: run all {len(BENCHMARK_NAMES)}. Names: {', '.join(BENCHMARK_NAMES)}.")
@click.option("--vs", "vs_tools", multiple=True, default=("git-lfs", "dvc", "mlflow"),
              help="Competitor tools to include (repeatable). Default: all three. Aether-Vault itself always runs.")
@click.option("--markdown", "markdown_out", type=click.Path(), default=None,
              help="Write a complete, ready-to-commit Markdown report (header/legend/methodology notes + every benchmark's table) to this path — for regenerating BENCHMARKS.md.")
@click.option("--save-json", "save_json_out", type=click.Path(), default=None,
              help="Save this run's av-only numbers as a JSON snapshot, for a future --baseline comparison.")
@click.option("--baseline", "baseline_path", type=click.Path(exists=True), default=None,
              help="Compare this run's av numbers against a prior --save-json snapshot and report any row that regressed past the 1.5x verdict threshold. Exits non-zero if any regression is found.")
@click.option("--repeat", "repeat", type=int, default=5, show_default=True,
              help="Run each benchmark this many times (each a fully independent run) and report the median -- lower per-benchmark noise than a single-shot timing.")
@click.option("--no-daemon", "no_daemon", is_flag=True, default=False,
              help="Force AV_NO_DAEMON=1 for every av subprocess this run spawns, capturing the cold (no background daemon) numbers instead of the product default. Not the default methodology -- see METHODOLOGY_NOTES.")
@click.option("--lowmem", "lowmem", is_flag=True, default=False,
              help="Run each benchmark in its own fresh subprocess, sequentially, waiting for --min-free-mb of free RAM "
                   "before each -- for machines where the combined run gets OOM-killed. Same report, same flags.")
@click.option("--min-free-mb", "min_free_mb", type=int, default=400, show_default=True,
              help="With --lowmem: free RAM required before a benchmark starts (a benchmark that never gets it is "
                   "reported as failed, never skipped silently).")
@click.option("--dump-results", "dump_results", type=click.Path(), default=None, hidden=True,
              help="Internal (--lowmem child): write the full results to this JSON file instead of a report.")
@click.option("--lite", "lite", is_flag=True, default=False,
              help="Measure AV Lite's absolute budgets (benchmarks/lite_budgets.json) instead of the comparison: "
                   "footprint, start-up, status, memory, add/commit and restore. Uses --repeat and --save-json.")
@click.option("--check", "check", is_flag=True, default=False,
              help="With --lite: exit 1 when a budget is exceeded. Budgets hold on the machine named in the file.")
@click.option("--record-only", "record_only", is_flag=True, default=False,
              help="With --lite: only report the numbers (CI, other machines).")
@click.option("--venv", "venv_path", type=click.Path(exists=True, file_okay=False), default=None,
              help="With --lite: reuse this AV Lite virtualenv instead of installing one.")
def benchmark(
    lite: bool, check: bool, record_only: bool, venv_path: str | None,
    only: tuple, vs_tools: tuple, markdown_out: str | None, save_json_out: str | None,
    baseline_path: str | None, repeat: int, no_daemon: bool, lowmem: bool, min_free_mb: int,
    dump_results: str | None,
) -> None:
    """(Development only) Run cross-tool benchmark comparisons against DVC, Git LFS, and MLflow.

    Requires an editable/dev install (`pip install -e .[dev,benchmarks]`) — see benchmarks/README.md
    for installing DVC/MLflow as comparison targets. A tool not found on PATH is skipped and
    labeled "not installed" in the output, never given a fabricated number.
    """
    json_mode = current_output_mode() == "json"
    if no_daemon:
        os.environ["AV_NO_DAEMON"] = "1"
    elif os.environ.get("AV_NO_DAEMON") and not json_mode and not lite:
        click.secho(
            "WARNING: AV_NO_DAEMON is set in this shell -- av numbers will NOT reflect the "
            "product default (native launcher + auto-spawned daemon). Unset it, or pass "
            "--no-daemon explicitly so the captured report says so honestly.",
            fg="yellow",
        )
    source_root = _root._find_source_root()
    benchmarks_dir = source_root / "benchmarks"
    if not benchmarks_dir.is_dir():
        msg = "av benchmark requires a development install; run from a git clone with `pip install -e .[dev]`"
        if json_mode:
            fail(None, "validation", msg, command="benchmark")
        click.secho(msg, fg="red")
        sys.exit(1)

    names = list(only) if only else BENCHMARK_NAMES
    invalid = [n for n in names if n not in BENCHMARK_NAMES]
    if invalid:
        msg = f"Unknown benchmark name(s): {', '.join(invalid)}. Valid names: {', '.join(BENCHMARK_NAMES)}"
        if json_mode:
            fail(None, "validation", msg, command="benchmark")
        click.secho(msg, fg="red")
        sys.exit(1)

    if str(source_root) not in sys.path:
        sys.path.insert(0, str(source_root))
    if lite:
        _lite_budgets(repeat, check and not record_only, venv_path, save_json_out, json_mode)
        return
    if check or record_only or venv_path:
        fail(None, "validation", "--check, --record-only and --venv go with --lite.", command="benchmark")
    from benchmarks.tool_runner import (
        METHODOLOGY_NOTES,
        compare_to_baseline,
        daemon_mode_label,
        print_regression_report,
        print_table,
        render_claim_summary,
        render_doc_header,
        result_to_markdown,
        results_from_json_full,
        results_to_json,
        results_to_json_full,
    )

    valid_competitors = {"git-lfs", "dvc", "mlflow"}
    invalid_tools = [t for t in vs_tools if t not in valid_competitors]
    if invalid_tools:
        msg = f"Unknown --vs tool(s): {', '.join(invalid_tools)}. Valid: {', '.join(sorted(valid_competitors))}"
        if json_mode:
            fail(None, "validation", msg, command="benchmark")
        click.secho(msg, fg="red")
        sys.exit(1)
    tool_order = ["av", *[t for t in vs_tools]]

    results = []
    markdown_chunks = []
    for name in names:
        if lowmem:
            result = _run_benchmark_in_subprocess(name, tool_order, repeat, no_daemon, min_free_mb,
                                                  json_mode, results_from_json_full)
        else:
            module = importlib.import_module(f"benchmarks.bench_{name}")
            try:
                result = module.run(tool_order=tool_order, repeat=repeat)
            except TypeError:
                # A benchmark whose run() predates the `repeat` parameter (e.g. a
                # storage-byte-count benchmark with nothing to average) -- call it the old way.
                result = module.run(tool_order=tool_order)
        if dump_results is None and not json_mode:
            print_table(result)
        results.append(result)
        markdown_chunks.append(result_to_markdown(result))

    if dump_results is not None:
        # --lowmem child: hand the full dataclasses back to the parent and stop -- the
        # parent renders/saves/compares once, over every benchmark, exactly as a combined
        # run would, so there is one report path, not two.
        Path(dump_results).write_text(json.dumps(results_to_json_full(results)), encoding="utf-8")
        return

    if markdown_out:
        doc = (
            render_doc_header(source_root, repeat=repeat, daemon_mode=daemon_mode_label())
            + render_claim_summary(results) + "\n"
            + METHODOLOGY_NOTES + "\n".join(markdown_chunks)
        )
        Path(markdown_out).write_text(doc, encoding="utf-8")
        if not json_mode:
            click.echo(f"\nWrote {markdown_out}")
        # README's ratio only tracks a FULL default capture -- a `--only` subset is a
        # scratch/diagnostic run and must not rewrite the published number.
        if not only and not no_daemon:
            _sync_readme_benchmark_table(results)
            _sync_benchmark_displays(results)

    if save_json_out:
        Path(save_json_out).write_text(json.dumps(results_to_json(results), indent=2), encoding="utf-8")
        if not json_mode:
            click.echo(f"Saved benchmark snapshot to {save_json_out}")

    regressed = False
    findings = None
    if baseline_path:
        baseline = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        findings = compare_to_baseline(results, baseline)
        if not json_mode:
            regressed = print_regression_report(findings)
        else:
            regressed = any(f.get("regressed") for f in findings)

    if json_mode:
        emit_json(None, "benchmark", data={
            "results": results_to_json(results), "markdown_path": markdown_out,
            "json_snapshot_path": save_json_out, "regressions": findings, "regressed": regressed,
        })
        if regressed:
            sys.exit(1)
        return

    if regressed:
        sys.exit(1)
