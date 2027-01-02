"""Experiment workflow and reproducibility (V1.8.0): `av sweep`, `av compare`, `av card`,
`av repro`, and their SDK methods. Trials are tiny real subprocesses writing metrics.json."""
import json
import random
import textwrap

import pytest
from click.testing import CliRunner

from python.av_areas.runs.service import sweeps
from python.av_areas.runs.service import repro_state
from python.av_areas.runs.service import runtable
from python.av_cli.main import cli

TRIAL = textwrap.dedent('''
    import argparse, json, os, pathlib, sys
    p = argparse.ArgumentParser()
    p.add_argument("--lr", type=float)
    p.add_argument("--depth", type=int)
    p.add_argument("--fail", type=int, default=0)
    a = p.parse_args()
    if a.fail:
        sys.exit(3)
    loss = (a.lr - 3e-4) ** 2 * 1e6 + a.depth * 0.01
    pathlib.Path(os.environ["AV_TRIAL_DIR"], "metrics.json").write_text(json.dumps({"loss": loss, "depth": a.depth}))
''')

SPEC = {"params": {"lr": [1e-4, 3e-4], "depth": [2, 4]}, "command": "python trial.py --lr {lr} --depth {depth}",
        "metric": "loss", "direction": "min"}


def run_json(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, json.loads(result.output)


@pytest.fixture
def sweep_repo(repo, unreachable_client):
    (repo / "trial.py").write_text(TRIAL, encoding="utf-8")
    (repo / "spec.json").write_text(json.dumps(SPEC), encoding="utf-8")
    return repo


# --- spec and expansion ---------------------------------------------------------------

def test_spec_validation_names_the_problem():
    bad = [({}, "non-empty"), ({"params": {"a": []}, "command": "x", "metric": "m"}, "empty list"),
           ({"params": {"a": {"low": 3, "high": 1}}, "command": "x", "metric": "m"}, "low <= high"),
           ({"params": {"a": {"low": 0, "high": 1, "log": True}}, "command": "x", "metric": "m"}, "log range"),
           ({"params": {"a": [1]}, "command": "run {b}", "metric": "m"}, "no such key"),
           ({"params": {"a": [1]}, "command": "run", "metric": "m", "direction": "up"}, "direction"),
           ({"params": {"a": [1]}, "command": "run"}, "metric")]
    for spec, text in bad:
        with pytest.raises(sweeps.SweepError, match=text):
            sweeps.validate_spec(spec)


def test_grid_and_random_expansion_are_deterministic():
    spec = sweeps.validate_spec({"params": {"lr": [1, 2, 3], "d": [4, 5]}, "command": "x {lr} {d}", "metric": "m"})
    grid = sweeps.expand_trials(spec, random_k=None, seed=0)
    assert len(grid) == 6 and grid[0] == {"lr": 1, "d": 4} and grid[-1] == {"lr": 3, "d": 5}
    ranged = sweeps.validate_spec({"params": {"lr": {"low": 1e-5, "high": 1e-1, "log": True}, "n": {"low": 2, "high": 9, "int": True},
                                              "w": [1, 2]}, "command": "x {lr} {n} {w}", "metric": "m"})
    first = sweeps.expand_trials(ranged, random_k=20, seed=7)
    assert first == sweeps.expand_trials(ranged, random_k=20, seed=7) != sweeps.expand_trials(ranged, random_k=20, seed=8)
    assert all(1e-5 <= t["lr"] <= 1e-1 and isinstance(t["n"], int) and 2 <= t["n"] <= 9 and t["w"] in (1, 2) for t in first)
    with pytest.raises(sweeps.SweepError, match="--random"):
        sweeps.expand_trials(ranged, random_k=None, seed=0)
    with pytest.raises(sweeps.SweepError, match="K >= 1"):
        sweeps.expand_trials(ranged, random_k=0, seed=0)


def test_argv_is_split_before_substitution(tmp_path):
    argv = sweeps.build_argv("python train.py --name {name} --out {trial_dir}", {"name": "a b; rm -rf /"},
                             trial_dir=str(tmp_path), trial=0)
    assert argv[1:] == ["train.py", "--name", "a b; rm -rf /", "--out", str(tmp_path)]
    assert argv[0] != "python"  # this interpreter
    assert sweeps.build_argv("echo {unknown}", {}, trial_dir="d", trial=0) == ["echo", "{unknown}"]


# --- sweep CLI ------------------------------------------------------------------------

def test_sweep_end_to_end_and_best(sweep_repo):
    result, env = run_json("sweep", "create", "--name", "lr search", "--spec", "spec.json")
    assert result.exit_code == 0 and env["data"]["trials"] == 4
    sweep_id = env["data"]["id"]
    assert sweep_id.startswith("lr-search-")
    result, env = run_json("sweep", "run", sweep_id)
    assert result.exit_code == 0 and env["data"]["completed"] == 4 and env["data"]["failed"] == 0
    assert env["data"]["best"]["params"] == {"lr": 3e-4, "depth": 2}
    _, env = run_json("sweep", "best", sweep_id)
    assert env["data"]["trial"]["metrics"]["loss"] == pytest.approx(0.02)
    _, env = run_json("sweep", "best", sweep_id, "--metric", "depth", "--direction", "max")
    assert env["data"]["trial"]["params"]["depth"] == 4
    _, env = run_json("sweep", "list")
    assert [(s["id"], s["done"], s["trials"]) for s in env["data"]["sweeps"]] == [(sweep_id, 4, 4)]
    _, env = run_json("sweep", "show", sweep_id)
    assert all(t["run_id"] and t["status"] == "completed" for t in env["data"]["trials"])
    shown = run("sweep", "show", sweep_id)
    assert shown.exit_code == 0 and shown.output.count("completed") == 4 + 1  # header status + 4 trials
    assert "depth" in run("sweep", "best", sweep_id).output


def run(*args):
    return CliRunner().invoke(cli, list(args))


def test_sweep_parallel_matches_serial(sweep_repo):
    _, env = run_json("sweep", "create", "--name", "p", "--spec", "spec.json")
    result, env = run_json("sweep", "run", env["data"]["id"], "--parallel", "2")
    assert result.exit_code == 0 and env["data"]["completed"] == 4 and env["data"]["best"]["params"] == {"lr": 3e-4, "depth": 2}


def test_sweep_dry_run_runs_nothing_and_resume_retries_failures(sweep_repo):
    spec = {**SPEC, "params": {"lr": [3e-4], "depth": [2], "fail": [0, 1]}, "command": "python trial.py --lr {lr} --depth {depth} --fail {fail}"}
    (sweep_repo / "spec2.json").write_text(json.dumps(spec), encoding="utf-8")
    _, env = run_json("sweep", "create", "--name", "f", "--spec", "spec2.json")
    sweep_id = env["data"]["id"]
    _, env = run_json("sweep", "run", sweep_id, "--dry-run")
    assert env["data"]["dry_run"] and len(env["data"]["trials"]) == 2 and "--fail" in env["data"]["trials"][1]["argv"]
    assert all(t["status"] == "pending" for t in sweeps.load_sweep(sweep_repo, sweep_id)["trials"])
    _, env = run_json("sweep", "run", sweep_id)
    assert env["data"]["completed"] == 1 and env["data"]["failed"] == 1 and env["data"]["status"] == "partial"
    failed = [t for t in sweeps.load_sweep(sweep_repo, sweep_id)["trials"] if t["status"] == "failed"][0]
    assert failed["exit_code"] == 3
    # resuming reruns only the failed trial; --skip-failed leaves it alone
    _, env = run_json("sweep", "run", sweep_id, "--skip-failed")
    assert env["data"]["ran"] == 0
    _, env = run_json("sweep", "run", sweep_id)
    assert env["data"]["ran"] == 1


def test_sweep_errors_are_validation(sweep_repo):
    for args in (["sweep", "run", "nope"], ["sweep", "show", "nope"], ["sweep", "best", "nope"]):
        result, env = run_json(*args)
        assert result.exit_code == 15 and env["error"]["code"] == "validation"
    (sweep_repo / "bad.json").write_text("{nope", encoding="utf-8")
    result, _ = run_json("sweep", "create", "--name", "x", "--spec", "bad.json")
    assert result.exit_code == 15
    result, _ = run_json("sweep", "create", "--name", "x", "--spec", "spec.json", "--grid", "--random", "3")
    assert result.exit_code == 15
    _, env = run_json("sweep", "create", "--name", "y", "--spec", "spec.json")
    (sweep_repo / "spec.json").write_text(json.dumps({**SPEC, "metric": "absent"}), encoding="utf-8")
    result, env = run_json("sweep", "best", env["data"]["id"])
    assert result.exit_code == 15 and "no completed trial" in env["error"]["message"]


def test_trial_commit_files_under_the_trial_run(sweep_repo):
    """A trial that commits (no metrics.json) is read back from its tagged commit."""
    script = textwrap.dedent('''
        import pathlib, subprocess, sys
        pathlib.Path("artifact.txt").write_text("x" + sys.argv[1])
        subprocess.run([sys.executable, "-c", "from av_cli.main import cli; cli()", "commit", "-m", "t", "--no-upload",
                        "--metric", "loss=" + sys.argv[1]], check=True)
    ''')
    (sweep_repo / "committer.py").write_text(script, encoding="utf-8")
    spec = {"params": {"v": [0.5]}, "command": "python committer.py {v}", "metric": "loss"}
    (sweep_repo / "s3.json").write_text(json.dumps(spec), encoding="utf-8")
    assert run("add", ".").exit_code == 0
    _, env = run_json("sweep", "create", "--name", "c", "--spec", "s3.json")
    _, env = run_json("sweep", "run", env["data"]["id"])
    assert env["data"]["completed"] == 1 and env["data"]["best"]["metrics"] == {"loss": 0.5}


# --- compare ---------------------------------------------------------------------------

def test_compare_runs_from_a_sweep(sweep_repo):
    _, env = run_json("sweep", "create", "--name", "c", "--spec", "spec.json")
    sweep_id = env["data"]["id"]
    run_json("sweep", "run", sweep_id)
    trials = sweeps.load_sweep(sweep_repo, sweep_id)["trials"]
    ids = [trials[0]["run_id"], trials[1]["run_id"]]
    _, env = run_json("compare", "runs", *ids)
    rows = {r["metric"]: r for r in env["data"]["rows"]}
    assert [c["label"] for c in env["data"]["columns"]] == [i[:8] for i in ids]
    assert rows["loss"]["delta"][0] == 0 and rows["loss"]["delta"][1] == pytest.approx(trials[1]["metrics"]["loss"] - trials[0]["metrics"]["loss"])
    assert rows["loss"]["delta_pct"][1] == pytest.approx(rows["loss"]["delta"][1] / abs(trials[0]["metrics"]["loss"]) * 100)
    _, only = run_json("compare", "runs", *ids, "--metrics", "depth")
    assert [r["metric"] for r in only["data"]["rows"]] == ["depth"]
    md = run("compare", "runs", *ids, "--format", "md")
    assert md.exit_code == 0 and md.output.startswith("| metric |") and "loss" in md.output
    csv_out = sweep_repo / "t.csv"
    assert run("compare", "runs", *ids, "--format", "csv", "--out", str(csv_out)).exit_code == 0
    assert csv_out.read_text(encoding="utf-8").splitlines()[0] == f"metric,{ids[0][:8]},{ids[1][:8]}"
    result, env = run_json("compare", "runs", "not-a-run")
    assert result.exit_code == 15 and "no metrics" in env["error"]["message"]


def test_compare_commits_with_units_and_text_metrics(repo):
    def commit(msg, *metrics):
        (repo / f"{msg}.txt").write_text(msg, encoding="utf-8")
        assert run("add", ".").exit_code == 0
        args = ["commit", "-m", msg, "--no-upload"]
        for m in metrics:
            args += ["--metric", m]
        assert run(*args).exit_code == 0

    commit("a", "alt=1000", "alt__unit=m", "note=first", "zero=0")
    commit("b", "alt=1500", "alt__unit=m", "note=second", "zero=2", "extra=1")
    _, env = run_json("compare", "commits", "HEAD~1", "HEAD")
    rows = {r["metric"]: r for r in env["data"]["rows"]}
    assert "alt__unit" not in rows and rows["alt"]["unit"] == "m" and rows["alt"]["delta"] == [0, 500]
    assert rows["alt"]["delta_pct"][1] == pytest.approx(50.0)
    assert rows["note"]["delta"] == [None, None]                      # text: no delta
    assert rows["zero"]["delta_pct"][1] is None                       # zero base: no percentage
    assert rows["extra"]["values"] == [None, 1]                       # missing on the first column
    assert "alt [m]" in run("compare", "commits", "HEAD~1", "HEAD").output
    result, env = run_json("compare", "commits", "HEAD", "NOPE9999")
    assert result.exit_code == 15


def test_table_rendering_handles_nan_and_empty():
    table = runtable.build_table([{"label": "x", "metrics": {"m": float("nan")}}, {"label": "y", "metrics": {}}])
    assert "nan" in runtable.render(table, "table")
    assert runtable.render(runtable.build_table([{"label": "x", "metrics": {}}]), "csv") == "metric,x\n"


# --- cards -------------------------------------------------------------------------------

def test_model_and_data_cards(repo):
    np = pytest.importorskip("numpy")
    np.savez(repo / "weights.npz", w=np.zeros((10, 10), dtype="float32"), b=np.zeros(10, dtype="float32"))
    np.savez(repo / "table.npz", x=np.arange(50.0))
    (repo / "readme.txt").write_text("hi", encoding="utf-8")
    assert run("add", ".").exit_code == 0
    assert run("commit", "-m", "first model", "--no-upload", "--metric", "val_loss=0.31", "--metric", "val_loss__unit=nats",
               "--tag", "release").exit_code == 0
    _, env = run_json("card", "model", "HEAD")
    markdown = env["data"]["markdown"]
    assert "# Model card" in markdown and "val_loss | 0.31 nats" in markdown and "`release`" in markdown
    assert "110 parameters" in markdown and "weights.npz" in markdown
    assert env["data"]["metrics"] == {"val_loss": 0.31} and env["data"]["files"] == 3
    _, env = run_json("card", "data", "HEAD", "--no-inspect")
    assert "# Data card" in env["data"]["markdown"] and env["data"]["inspected"] == {}
    assert "# Model card" in run("card", "model").output
    # --out writes; --commit records the card through the one commit seam
    result, env = run_json("card", "model", "--commit")
    assert result.exit_code == 0 and env["data"]["committed"] and (repo / "MODEL_CARD.md").is_file()
    from python.av_engine.history import collect_all_commits

    tagged = [c for c in collect_all_commits(repo, 10) if "card:model" in (c.get("tags") or [])]
    assert len(tagged) == 1 and tagged[0]["hash"] == env["data"]["committed"]
    result, env = run_json("card", "model", "NOPE9999")
    assert result.exit_code == 15


# --- reproducibility ---------------------------------------------------------------------

def test_capture_restore_round_trips_python_and_numpy_rng(tmp_path):
    np = pytest.importorskip("numpy")
    state = repro_state.capture(tmp_path / "s.json")
    expected = (random.random(), np.random.rand(3).tolist())
    random.random(), np.random.rand(5)  # move both generators on
    assert repro_state.restore(tmp_path / "s.json")["restored"][:2] == ["python", "numpy"]
    assert (random.random(), np.random.rand(3).tolist()) == expected
    assert repro_state.restore(state)["restored"][:2] == ["python", "numpy"]
    assert json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))["version"] == 1


def test_torch_flags_and_rng_round_trip(tmp_path):
    torch = pytest.importorskip("torch")
    torch.manual_seed(5)
    state = repro_state.capture()
    expected = torch.rand(4)
    torch.rand(10)
    torch.set_float32_matmul_precision("medium")
    restored = repro_state.restore(state)["restored"]
    assert "torch-cpu" in restored and "torch-flags" in restored
    assert torch.equal(torch.rand(4), expected)
    assert torch.get_float32_matmul_precision() == state["torch"]["float32_matmul_precision"]


def test_restore_from_env_is_a_noop_without_a_state_file(monkeypatch, tmp_path):
    monkeypatch.delenv(repro_state.STATE_ENV, raising=False)
    assert repro_state.restore_from_env() is None
    repro_state.capture(tmp_path / "s.json")
    monkeypatch.setenv(repro_state.STATE_ENV, str(tmp_path / "s.json"))
    assert "python" in repro_state.restore_from_env()["restored"]


def test_env_snapshot_carries_precision_without_changing_its_id(repo):
    (repo / "x.txt").write_text("x", encoding="utf-8")
    _, env = run_json("env", "snapshot")
    snap = json.loads((repo / ".av" / "env_snapshot.json").read_text(encoding="utf-8"))
    assert "env" in snap["precision"]
    from python.av_cli.core import env_snapshot_id

    stripped = {k: v for k, v in snap.items() if k != "precision"}
    assert env_snapshot_id(snap) == env_snapshot_id(stripped) == env["data"]["id"]


DETERMINISTIC = textwrap.dedent('''
    import json, os, pathlib
    pathlib.Path("out.txt").write_text("result=42")
    pathlib.Path(os.environ["AV_TRIAL_DIR"], "metrics.json").write_text(json.dumps({"loss": 0.5, "acc": 0.9}))
''')
FLAKY = textwrap.dedent('''
    import json, os, pathlib, random
    pathlib.Path("out.txt").write_text(str(random.random()))
    pathlib.Path(os.environ["AV_TRIAL_DIR"], "metrics.json").write_text(json.dumps({"loss": 0.5 + random.random(), "acc": 0.9}))
''')


def _record_run(repo, monkeypatch, script):
    monkeypatch.setenv("AV_RUN_ID", "run-ref")
    (repo / "job.py").write_text(script, encoding="utf-8")
    (repo / "out.txt").write_text("result=42", encoding="utf-8")
    assert run("add", ".").exit_code == 0
    assert run("commit", "-m", "ref", "--no-upload", "--metric", "loss=0.5", "--metric", "acc=0.9").exit_code == 0
    monkeypatch.delenv("AV_RUN_ID")
    result, env = run_json("repro", "capture", "--run", "run-ref", "--cmd", "python job.py", "--outputs", "out.txt")
    assert result.exit_code == 0 and env["data"]["recipe"]["command"] == "python job.py"


def test_repro_check_passes_for_a_deterministic_job(repo, unreachable_client, monkeypatch):
    _record_run(repo, monkeypatch, DETERMINISTIC)
    result, env = run_json("repro", "check", "run-ref")
    assert result.exit_code == 0 and env["data"]["ok"]
    assert {r["metric"]: r["ok"] for r in env["data"]["metrics"]} == {"acc": True, "loss": True}
    assert env["data"]["outputs"][0]["path"] == "out.txt" and env["data"]["outputs"][0]["ok"]
    _, only = run_json("repro", "check", "run-ref", "--metrics", "loss")
    assert [r["metric"] for r in only["data"]["metrics"]] == ["loss"]
    assert "reproduces" in run("repro", "check", "run-ref").output


def test_repro_check_fails_with_a_per_item_report(repo, unreachable_client, monkeypatch):
    _record_run(repo, monkeypatch, FLAKY)
    result, env = run_json("repro", "check", "run-ref")
    assert result.exit_code == 15 and env["error"]["code"] == "validation"
    report = env["error"]["data"]
    assert report["ok"] is False
    assert {r["metric"]: r["ok"] for r in report["metrics"]}["acc"] is True
    assert {r["metric"]: r["ok"] for r in report["metrics"]}["loss"] is False
    assert report["outputs"][0]["ok"] is False and report["outputs"][0]["reason"] == "bytes differ"
    # a loose tolerance accepts the metric drift (the output file still differs byte-for-byte)
    _, loose = run_json("repro", "check", "run-ref", "--metrics", "loss", "--rtol", "10", "--outputs", "nothing-*.bin")
    assert loose["ok"] and loose["data"]["metrics"][0]["ok"]


def test_repro_check_compares_array_outputs_numerically(repo, unreachable_client, monkeypatch):
    np = pytest.importorskip("numpy")
    script = textwrap.dedent('''
        import json, os, pathlib
        import numpy as np
        np.save("out.npy", np.array([1.0, 2.0, 3.0 + 1e-9]))
        pathlib.Path(os.environ["AV_TRIAL_DIR"], "metrics.json").write_text(json.dumps({"loss": 0.5}))
    ''')
    monkeypatch.setenv("AV_RUN_ID", "run-np")
    (repo / "job.py").write_text(script, encoding="utf-8")
    np.save(repo / "out.npy", np.array([1.0, 2.0, 3.0]))
    assert run("add", ".").exit_code == 0
    assert run("commit", "-m", "ref", "--no-upload", "--metric", "loss=0.5").exit_code == 0
    monkeypatch.delenv("AV_RUN_ID")
    ok, env = run_json("repro", "check", "run-np", "--cmd", "python job.py", "--outputs", "out.npy")
    assert ok.exit_code == 0 and env["data"]["outputs"][0]["ok"] and env["data"]["outputs"][0]["max_abs"] == pytest.approx(1e-9, rel=1e-3)
    np.save(repo / "out.npy", np.array([1.0, 2.0, 3.0]))
    bad, env = run_json("repro", "check", "run-np", "--cmd", "python job.py", "--outputs", "out.npy", "--rtol", "1e-12")
    assert bad.exit_code == 15 and "differs" in env["error"]["data"]["outputs"][0]["reason"]


def test_repro_check_without_a_command_or_anything_to_compare(repo, unreachable_client):
    result, env = run_json("repro", "check", "ghost")
    assert result.exit_code == 15 and "no command" in env["error"]["message"]
    result, env = run_json("repro", "check", "ghost", "--cmd", "python -V")
    assert result.exit_code == 15 and "nothing to compare" in env["error"]["message"]


def test_repro_check_reuses_a_sweep_trials_command(sweep_repo):
    _, env = run_json("sweep", "create", "--name", "r", "--spec", "spec.json")
    run_json("sweep", "run", env["data"]["id"])
    trial = sweeps.load_sweep(sweep_repo, env["data"]["id"])["trials"][0]
    result, env = run_json("repro", "check", trial["run_id"])
    assert result.exit_code == 0 and {r["metric"] for r in env["data"]["metrics"]} == {"loss", "depth"}


# --- SDK ----------------------------------------------------------------------------------

def test_sdk_sweep_card_and_repro(sweep_repo, monkeypatch):
    from python.av_sdk import Repo, SDKError

    with Repo(sweep_repo) as r:
        created = r.sweep_create("sdk", SPEC)
        assert created["trials"] == 4
        assert r.sweep_run(created["id"], dry_run=True)["dry_run"]
        done = r.sweep_run(created["id"], parallel=2)
        assert done["completed"] == 4 and done["best"]["params"] == {"lr": 3e-4, "depth": 2}
        with pytest.raises(SDKError) as caught:
            r.sweep_create("bad", {"params": {}})
        assert caught.value.code == "validation"
        run_id = done["best"]["run_id"]
        assert r.repro_check(run_id)["ok"]
        (sweep_repo / "w.txt").write_text("w", encoding="utf-8")
        r.add("w.txt")
        r.commit("one", metrics={"m": 1}, no_upload=True)
        card = r.card("model", out="cards/m.md", commit=True)
        assert card["committed"] and (sweep_repo / "cards" / "m.md").is_file() and "# Model card" in card["markdown"]
        with pytest.raises(SDKError):
            r.card("bogus")
        with pytest.raises(SDKError):
            r.card("model", "NOPE9999")
