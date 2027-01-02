"""`av quant`: performance metrics, look-ahead audit, CV manifests, deflated Sharpe / PBO, backtests (V1.8.0)."""
import json
import math

import pytest
from click.testing import CliRunner

np = pytest.importorskip("numpy")

from python.av_areas.research.service import quant  # noqa: E402
from python.av_cli.main import cli  # noqa: E402
from python.av_engine.sci.formats import SciError  # noqa: E402


def run(*args):
    return CliRunner().invoke(cli, list(args))


def run_json(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, json.loads(result.output)


def write_csv(path, **columns):
    names = list(columns)
    rows = zip(*[columns[n] for n in names])
    path.write_text(",".join(names) + "\n" + "\n".join(",".join(str(v) for v in row) for row in rows) + "\n", encoding="utf-8")
    return str(path)


# --- performance metrics ------------------------------------------------------------------------

def test_drawdown_duration_and_totals_match_a_hand_worked_curve():
    m = quant.perf_metrics([0.1, -0.5, 0.2, 0.05], periods=252)        # equity 1, 1.1, 0.55, 0.66, 0.693
    assert m["max_drawdown"] == pytest.approx(0.5) and m["max_drawdown_duration"] == 3
    assert m["total_return"] == pytest.approx(1.1 * 0.5 * 1.2 * 1.05 - 1) and m["hit_rate"] == 0.75
    assert m["calmar"] == pytest.approx(m["ann_return"] / 0.5)


def test_sharpe_sortino_and_annualisation():
    r = np.array([0.02, -0.01] * 50)
    m = quant.perf_metrics(r, periods=252)
    assert m["sharpe_period"] == pytest.approx(r.mean() / r.std(ddof=1))
    assert m["sharpe"] == pytest.approx(m["sharpe_period"] * math.sqrt(252))
    downside = math.sqrt(np.mean(np.minimum(r, 0) ** 2))
    assert m["sortino"] == pytest.approx(r.mean() / downside * math.sqrt(252))
    assert m["ann_vol"] == pytest.approx(r.std(ddof=1) * math.sqrt(252))
    rf = quant.perf_metrics(r, periods=252, rf=0.0252)                     # 0.0001 per period
    assert rf["sharpe_period"] == pytest.approx((r.mean() - 0.0001) / r.std(ddof=1))
    assert quant.periods_per_year("weekly") == 52 and quant.periods_per_year("12") == 12


def test_constant_returns_have_no_sharpe_instead_of_infinity():
    m = quant.perf_metrics([0.01] * 20, periods=252)
    assert m["sharpe"] is None and m["sortino"] is None and m["max_drawdown"] == 0.0 and m["calmar"] is None
    assert m["ann_return"] == pytest.approx(1.01 ** 252 - 1)


def test_benchmark_and_turnover():
    r = np.array([0.01, 0.02, -0.01, 0.03])
    m = quant.perf_metrics(r, periods=4, benchmark=np.array([0.0, 0.01, 0.0, 0.02]), positions=np.array([0.0, 1.0, 1.0, -1.0]))
    active = np.array([0.01, 0.01, -0.01, 0.01])
    assert m["information_ratio"] == pytest.approx(active.mean() / active.std(ddof=1) * 2)
    assert m["tracking_error"] == pytest.approx(active.std(ddof=1) * 2)
    assert m["turnover"] == pytest.approx((1 + 0 + 2) / 3) and m["turnover_annual"] == pytest.approx(4 * (1 + 0 + 2) / 3)


def test_bad_return_inputs():
    with pytest.raises(SciError, match="at least 2"):
        quant.perf_metrics([0.1], periods=252)
    with pytest.raises(SciError, match="-100%"):
        quant.perf_metrics([0.1, -1.5], periods=252)
    with pytest.raises(SciError, match="same length"):
        quant.perf_metrics([0.1, 0.2], periods=252, benchmark=np.array([0.1]))
    with pytest.raises(SciError, match="--freq"):
        quant.periods_per_year("fortnightly")


def test_ic_perfect_random_and_per_date():
    signal = np.arange(50.0)
    assert quant.ic_stats(signal, 2 * signal + 1) == {"ic": pytest.approx(1.0), "rank_ic": pytest.approx(1.0), "ic_std": None,
                                                     "ic_periods": 1, "ic_t": None, "ic_ir": None}
    assert quant.ic_stats(signal, -signal ** 3)["rank_ic"] == pytest.approx(-1.0)        # monotone: rank IC is exactly -1
    rng = np.random.default_rng(0)
    dates = np.repeat(np.arange(300), 20)
    noise = quant.ic_stats(rng.normal(size=6000), rng.normal(size=6000), dates)
    assert abs(noise["ic"]) < 0.03 and noise["ic_periods"] == 300 and abs(noise["ic_t"]) < 4
    s = rng.normal(size=6000)
    y = 0.3 * s + rng.normal(size=6000)
    signal_ic = quant.ic_stats(s, y, dates)
    direct = float(np.mean([np.corrcoef(s[dates == d], y[dates == d])[0, 1] for d in range(300)]))
    assert signal_ic["ic"] == pytest.approx(direct, abs=1e-12) and 0.2 < signal_ic["ic"] < 0.35     # population value 0.287
    assert signal_ic["ic_t"] > 15 and signal_ic["ic_ir"] > 1
    with pytest.raises(SciError, match="undefined"):
        quant.ic_stats(np.ones(10), np.arange(10.0))


def test_cli_metrics_file_record_and_errors(repo):
    r = [0.01, -0.02, 0.015, 0.03, -0.005, 0.02]
    data = write_csv(repo / "r.csv", date=[f"2024-01-0{i + 1}" for i in range(6)], ret=r, bench=[0.0] * 6,
                     pos=[0, 1, 1, 0, 1, 1], sig=[1, 2, 3, 4, 5, 6], fwd=[2, 4, 6, 8, 10, 12])
    result, env = run_json("quant", "metrics", data, "--returns-col", "ret", "--benchmark-col", "bench", "--positions-col", "pos",
                           "--ic", "fwd", "--signal-col", "sig", "--freq", "daily")
    m = env["data"]["metrics"]
    assert result.exit_code == 0 and m["n"] == 6 and m["ic"] == pytest.approx(1.0) and "information_ratio" in m and "turnover" in m
    assert env["data"]["recorded_metrics"]["quant.sharpe"] == m["sharpe"]
    assert "sharpe" in run("quant", "metrics", data, "--returns-col", "ret").output
    result, env = run_json("quant", "metrics", data, "--returns-col", "ret", "--record")
    assert result.exit_code == 0 and env["data"]["committed"]
    from python.av_engine.history import collect_all_commits

    newest = collect_all_commits(repo, 1)[0]
    assert newest["metrics"]["quant.sharpe"] == pytest.approx(env["data"]["metrics"]["sharpe"]) and "quant:metrics" in newest["tags"]
    for args, text in ((["--returns-col", "nope"], "no column"), ([], "give --returns-col"), (["--ic", "fwd"], "go together"),
                       (["--returns-col", "ret", "--freq", "weird"], "--freq")):
        result, env = run_json("quant", "metrics", data, *args)
        assert result.exit_code == 15 and text in env["error"]["message"], env


# --- look-ahead audit --------------------------------------------------------------------------------

def features_and_labels(tmp_path, *, late_rows=(), leaky=False, overlap=False):
    n = 40
    decision = [f"2024-02-{d:02d}" for d in range(1, 29)] + [f"2024-03-{d:02d}" for d in range(1, 13)]
    observed = list(decision)
    for row in late_rows:
        observed[row] = "2024-04-01"
    rng = np.random.default_rng(3)
    label = rng.normal(size=n)
    feat = (label + rng.normal(scale=1e-3, size=n)) if leaky else rng.normal(size=n)
    ends = [f"2024-04-{(i % 20) + 1:02d}" if overlap else d for i, d in enumerate(decision)]
    return (write_csv(tmp_path / "f.csv", t=decision, ft=observed, key=["A"] * n, x=feat, y=rng.normal(size=n)),
            write_csv(tmp_path / "l.csv", t=decision, key=["A"] * n, label=label, end=ends))


def test_clean_features_pass(tmp_path):
    f, l = features_and_labels(tmp_path)
    result, env = run_json("quant", "leakage", "--features", f, "--labels", l, "--time-col", "t", "--feature-time-col", "ft", "--key-col", "key")
    assert result.exit_code == 0 and env["data"]["look_ahead_violations"] == 0 and env["data"]["rows_matched"] == 40
    assert "No look-ahead" in run("quant", "leakage", "--features", f, "--labels", l, "--time-col", "t").output


def test_future_observed_features_are_a_validation_failure_with_examples(tmp_path):
    f, l = features_and_labels(tmp_path, late_rows=(3, 7))
    result, env = run_json("quant", "leakage", "--features", f, "--labels", l, "--time-col", "t", "--feature-time-col", "ft")
    assert result.exit_code == 15 and "2 row(s) use a feature observed after" in env["error"]["message"]
    report = env["error"]["data"]
    assert report["look_ahead_violations"] == 2 and [e["row"] for e in report["examples"]] == [3, 7]


def test_too_good_features_and_overlapping_windows(tmp_path):
    f, l = features_and_labels(tmp_path, leaky=True)
    result, env = run_json("quant", "leakage", "--features", f, "--labels", l, "--time-col", "t")
    assert result.exit_code == 15 and "too correlated" in env["error"]["message"]
    assert env["error"]["data"]["suspicious_features"][0]["feature"] == "x"
    f, l = features_and_labels(tmp_path, overlap=True)
    result, env = run_json("quant", "leakage", "--features", f, "--labels", l, "--time-col", "t", "--label-time-col", "end")
    assert result.exit_code == 0 and env["data"]["overlapping_label_windows"] > 0
    assert "purged CV" in run("quant", "leakage", "--features", f, "--labels", l, "--time-col", "t", "--label-time-col", "end").output


def test_leakage_input_errors(tmp_path):
    f, l = features_and_labels(tmp_path)
    for extra, text in ((["--time-col", "nope"], "no column"), (["--time-col", "t", "--feature-time-col", "zz"], "no column"),
                        (["--time-col", "t", "--label-col", "zz"], "no label column"), (["--time-col", "t", "--key-col", "zz"], "must be a column")):
        result, env = run_json("quant", "leakage", "--features", f, "--labels", l, *extra)
        assert result.exit_code == 15 and text in env["error"]["message"], env
    short = write_csv(tmp_path / "short.csv", label=[1, 2, 3])
    result, env = run_json("quant", "leakage", "--features", f, "--labels", short, "--time-col", "t")
    assert result.exit_code == 15 and "differ in length" in env["error"]["message"]


# --- CV manifests ----------------------------------------------------------------------------------------

def covered(ranges):
    return {i for a, b in ranges for i in range(a, b)}


def test_purged_kfold_removes_exactly_the_purge_and_embargo_zones():
    times = np.arange(100).astype("datetime64[D]")
    m = quant.split_manifest(times, n_splits=5, purge=2, embargo=0.02)
    assert m["method"] == "purged-kfold" and len(m["folds"]) == 5 and m["n_samples"] == 100
    tests = [set(range(*f["test_range"])) for f in m["folds"]]
    assert set().union(*tests) == set(range(100)) and sum(len(t) for t in tests) == 100      # blocks tile the samples
    f1 = m["folds"][1]
    assert f1["test_range"] == [20, 40] and f1["train_ranges"] == [[0, 18], [42, 100]] and f1["removed"] == 4
    assert m["folds"][0]["train_ranges"] == [[22, 100]]                                     # nothing before the first block to purge
    for fold, test in zip(m["folds"], tests):
        assert not (covered(fold["train_ranges"]) & test) and fold["train_size"] == len(covered(fold["train_ranges"]))


def test_exact_purge_uses_label_end_times():
    times = np.arange(20).astype("datetime64[D]")
    ends = times + np.timedelta64(3, "D")                    # every label spans 3 days past its decision day
    m = quant.split_manifest(times, label_times=ends, n_splits=4)
    fold = m["folds"][1]                                      # test block is samples 5..9
    assert fold["train_ranges"] == [[0, 2], [10, 20]]         # samples 2,3,4 end on/after day 5, so they are purged
    assert m["params"]["exact_purge"] is True


def test_unsorted_times_are_sorted_and_the_hash_is_stable():
    times = np.arange(40).astype("datetime64[D]")
    shuffled = times[np.random.default_rng(0).permutation(40)]
    a, b = quant.split_manifest(times, n_splits=4), quant.split_manifest(shuffled, n_splits=4)
    assert a["sha256"] == b["sha256"] and a["folds"][0]["test_time"] == ["1970-01-01", "1970-01-10"]
    assert quant.split_manifest(times, n_splits=5)["sha256"] != a["sha256"]


def test_walk_forward_rolling_and_expanding():
    times = np.arange(100).astype("datetime64[D]")
    m = quant.split_manifest(times, walk_forward=True, train=40, test=10, purge=2)
    assert [f["test_range"] for f in m["folds"]] == [[42, 52], [52, 62], [62, 72], [72, 82], [82, 92]]
    assert m["folds"][0]["train_ranges"] == [[0, 40]] and m["folds"][1]["train_ranges"] == [[10, 50]]
    grown = quant.split_manifest(times, walk_forward=True, train=40, test=10, purge=2, expanding=True)
    assert grown["folds"][2]["train_ranges"] == [[0, 60]]
    for fold in m["folds"]:
        assert max(b for _, b in fold["train_ranges"]) + 2 <= fold["test_range"][0]


def test_split_errors():
    t = np.arange(10).astype("datetime64[D]")
    for kwargs, text in (({"n_splits": 1}, "between 2"), ({"embargo": 1.5}, "fraction"), ({"purge": -1}, "purge"),
                         ({"walk_forward": True}, "--train N and --test M"), ({"walk_forward": True, "train": 9, "test": 5}, "too few")):
        with pytest.raises(SciError, match=text):
            quant.split_manifest(t, **kwargs)
    with pytest.raises(SciError, match="at least 4"):
        quant.split_manifest(t[:3])


def test_cli_cv_out_and_commit(repo):
    data = write_csv(repo / "t.csv", ts=[f"2024-01-{d:02d}" for d in range(1, 29)], v=list(range(28)))
    result, env = run_json("quant", "cv", "--times", data, "--time-col", "ts", "--n-splits", "4", "--purge", "1", "--out", "m.json")
    assert result.exit_code == 0 and json.loads((repo / "m.json").read_text(encoding="utf-8"))["sha256"] == env["data"]["sha256"]
    assert "purged-kfold" in run("quant", "cv", "--times", data, "--time-col", "ts").output
    result, env = run_json("quant", "cv", "--times", data, "--time-col", "ts", "--walk-forward", "--train", "10", "--test", "5", "--commit")
    assert result.exit_code == 0 and env["data"]["committed"] and (repo / "quant" / "cv-manifest.json").is_file()
    from python.av_engine.history import collect_all_commits

    assert collect_all_commits(repo, 1)[0]["metrics"]["quant.cv.folds"] == len(env["data"]["folds"])
    assert run_json("quant", "cv", "--times", data, "--time-col", "nope")[0].exit_code == 15


# --- deflated Sharpe and PBO ----------------------------------------------------------------------------------

def test_expected_max_sharpe_matches_the_extreme_value_of_normals():
    assert quant.expected_max_sharpe(1.0, 100) == pytest.approx(2.51, abs=0.05)         # E[max of 100 N(0,1)] = 2.508
    assert quant.expected_max_sharpe(4.0, 100) == pytest.approx(2 * quant.expected_max_sharpe(1.0, 100))
    assert quant.expected_max_sharpe(1.0, 1) == 0.0


def test_dsr_penalises_trials_and_rewards_observations():
    sharpes = list(np.random.default_rng(0).normal(0.0, 0.05, size=50))
    sharpes[7] = 0.25
    base = quant.deflated_sharpe(sharpes, observations=500)
    assert base["sharpe_best"] == 0.25 and 0 < base["dsr"] < 1 and base["psr_vs_zero"] > base["dsr"]
    assert quant.deflated_sharpe(sharpes, observations=2000)["dsr"] > base["dsr"]
    assert quant.deflated_sharpe(sharpes, observations=500, trials=500)["dsr"] < base["dsr"]
    assert base["p_value"] == pytest.approx(1 - base["dsr"])
    skewed = quant.deflated_sharpe(sharpes, observations=500, skew=-1.0, kurtosis=8.0)
    assert skewed["dsr"] < base["dsr"]                                                    # fat left tail: less confidence


def test_dsr_separates_skill_from_the_best_of_many_noise_strategies():
    rng = np.random.default_rng(42)
    noise = rng.normal(0.0, 0.01, size=(500, 200))                         # 200 zero-skill strategies
    sharpes = noise.mean(0) / noise.std(0, ddof=1)
    lucky = quant.deflated_sharpe(sharpes, observations=500)
    assert lucky["psr_vs_zero"] > lucky["dsr"] and lucky["dsr"] < 0.95        # the best looks fine alone, not after deflation
    skilled = rng.normal(0.0, 0.01, size=(500, 5))
    skilled[:, 0] += 0.004
    real = skilled.mean(0) / skilled.std(0, ddof=1)
    assert quant.deflated_sharpe(real, observations=500)["dsr"] > 0.99


def test_dsr_input_errors():
    for kwargs, text in (({"sharpes": [0.1], "observations": 100}, "at least 2"), ({"sharpes": [0.1, 0.2], "observations": 2}, "at least 3"),
                         ({"sharpes": [0.1, 0.2, 0.3], "observations": 100, "trials": 2}, "smaller"),
                         ({"sharpes": [0.1, 0.2], "observations": 100, "kurtosis": -500.0}, "non-positive")):
        with pytest.raises(SciError, match=text):
            quant.deflated_sharpe(**kwargs)
    assert quant.deflated_sharpe([0.1], observations=100, variance=0.01, trials=10)["trials"] == 10


def test_pbo_noise_versus_a_real_edge():
    rng = np.random.default_rng(7)
    noise = rng.normal(0.0, 0.01, size=(400, 20))
    assert quant.pbo(noise, splits=8)["pbo"] == pytest.approx(0.5, abs=0.2)
    edge = noise.copy()
    edge[:, 0] += 0.01
    result = quant.pbo(edge, splits=8)
    assert result["pbo"] < 0.05 and result["combinations"] == 70 and result["strategies"] == 20
    with pytest.raises(SciError, match="2 strategy"):
        quant.pbo(np.zeros((100, 1)))
    with pytest.raises(SciError, match="even"):
        quant.pbo(noise, splits=7)
    with pytest.raises(SciError, match="too few"):
        quant.pbo(noise[:10], splits=8)


def make_sweep(repo, sharpes, n=500):
    from python.av_areas.runs.service import sweeps

    spec = sweeps.validate_spec({"params": {"i": list(range(len(sharpes)))}, "command": "python x.py {i}", "metric": "sharpe_period"})
    sweep = sweeps.create_sweep(repo, "q", spec, random_k=None, seed=0)
    for trial, value in zip(sweep["trials"], sharpes):
        trial.update(status="completed", metrics={"sharpe_period": value, "n": n, "skew": 0.0, "kurtosis": 3.0})
    sweeps.save_sweep(repo, sweep)
    return sweep["id"]


def test_cli_dsr_from_a_sweep_a_file_and_pbo(repo):
    rng = np.random.default_rng(1)
    sharpes = [float(x) for x in rng.normal(0, 0.05, size=30)]
    sweep_id = make_sweep(repo, sharpes)
    result, env = run_json("quant", "dsr", "--sweep", sweep_id, "--record")
    d = env["data"]["dsr"]
    assert result.exit_code == 0 and d["trials"] == 30 and d["observations"] == 500 and env["data"]["committed"]
    assert env["data"]["recorded_metrics"]["quant.dsr"] == pytest.approx(d["dsr"])
    (repo / "s.json").write_text(json.dumps(sharpes), encoding="utf-8")
    _, from_file = run_json("quant", "dsr", "--sharpes", "s.json", "--obs", "500")
    assert from_file["data"]["dsr"]["dsr"] == pytest.approx(d["dsr"])
    assert run("quant", "dsr", "--sharpes", "s.json", "--obs", "500", "--trials", "300").exit_code == 0
    matrix = rng.normal(0, 0.01, size=(320, 6))
    write_csv(repo / "m.csv", **{f"s{i}": matrix[:, i] for i in range(6)})
    result, env = run_json("quant", "dsr", "--pbo", "--returns-matrix", "m.csv", "--pbo-splits", "8")
    assert result.exit_code == 0 and "dsr" not in env["data"] and 0 <= env["data"]["pbo"]["pbo"] <= 1
    for args, text in ((["--sharpes", "s.json"], "--obs is required"), ([], "give --sweep"), (["--pbo"], "--returns-matrix"),
                       (["--sweep", "nope"], "no sweep")):
        result, env = run_json("quant", "dsr", *args)
        assert result.exit_code == 15 and text in env["error"]["message"], env


def test_dsr_result_gates_promotion_through_policy(repo):
    sweep_id = make_sweep(repo, [0.05, 0.04, 0.045, 0.2, 0.01], n=800)
    (repo / "model.txt").write_text("m", encoding="utf-8")
    assert run("add", "model.txt").exit_code == 0 and run("commit", "-m", "base", "--no-upload").exit_code == 0
    assert run_json("quant", "dsr", "--sweep", sweep_id, "--record")[0].exit_code == 0
    assert run("policy", "set", "main", "quant.dsr", ">", "--threshold", "0.95").exit_code == 0
    assert run("promote", "--into", "main").exit_code == 0
    assert run("policy", "set", "main", "quant.dsr", ">", "--threshold", "0.9999").exit_code == 0     # stricter than the recorded DSR
    assert run("promote", "--into", "main").exit_code == 16


# --- backtests ----------------------------------------------------------------------------------------------------

def make_backtest(root, *, trades=True):
    root.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(5)
    equity = 100 * np.cumprod(1 + rng.normal(0.001, 0.01, size=250))
    write_csv(root / "equity.csv", day=list(range(250)), equity=equity)
    if trades:
        write_csv(root / "trades.csv", id=list(range(10)), pnl=[5, -2, 3, 4, -1, 2, -3, 6, 1, 1])
    (root / "config.json").write_text(json.dumps({"lookback": 20}), encoding="utf-8")
    return equity


def test_backtest_records_a_run_and_a_commit(repo):
    equity = make_backtest(repo / "bt")
    (repo / "data.txt").write_text("prices", encoding="utf-8")
    assert run("add", "data.txt").exit_code == 0 and run("commit", "-m", "data", "--no-upload").exit_code == 0
    result, env = run_json("quant", "backtest", "bt", "--data-ref", "HEAD", "--run", "momentum-v1")
    assert result.exit_code == 0, result.output
    data = env["data"]
    returns = equity[1:] / equity[:-1] - 1
    assert data["metrics"]["n"] == 249 and data["metrics"]["sharpe_period"] == pytest.approx(returns.mean() / returns.std(ddof=1))
    assert data["recorded_metrics"]["quant.win_rate"] == 0.7 and data["recorded_metrics"]["quant.trades"] == 10
    from python.av_engine.history import collect_all_commits, load_commit_local

    newest = collect_all_commits(repo, 1)[0]
    assert newest["hash"] == data["committed"] and f"run:{data['run_id']}" in newest["tags"] and "backtest" in newest["tags"]
    assert any(t.startswith("data:") for t in newest["tags"]) and newest["metrics"]["quant.sharpe"] == pytest.approx(data["metrics"]["sharpe"])
    tree = load_commit_local(repo, newest["hash"])["tree"]
    assert {"bt/equity.csv", "bt/trades.csv", "bt/config.json", "bt/backtest.json"} <= set(tree)
    summary = json.loads((repo / "bt" / "backtest.json").read_text(encoding="utf-8"))
    assert summary["data_commit"] == data["data_commit"] and summary["config_file"] == "config.json"
    # the new run is comparable like any other
    _, compared = run_json("compare", "runs", data["run_id"])
    assert any(row["metric"] == "quant.sharpe" for row in compared["data"]["rows"])
    assert "Backtest momentum-v1 recorded as run" in run("quant", "backtest", "bt", "--run", "momentum-v1").output


def test_backtest_from_a_returns_column_and_error_cases(repo, tmp_path_factory):
    (repo / "r").mkdir()
    write_csv(repo / "r" / "returns.csv", returns=[0.01, -0.02, 0.03, 0.01, -0.01])
    result, env = run_json("quant", "backtest", "r")
    assert result.exit_code == 0 and env["data"]["metrics"]["n"] == 5 and env["data"]["trades_file"] is None
    (repo / "empty").mkdir()
    result, env = run_json("quant", "backtest", "empty")
    assert result.exit_code == 15 and "no equity file" in env["error"]["message"]
    make_backtest(repo / "bad")
    result, env = run_json("quant", "backtest", "bad", "--data-ref", "NOPE9999")
    assert result.exit_code == 15 and "--data-ref" in env["error"]["message"]
    write_csv(repo / "bad" / "equity.csv", equity=[1.0, -2.0, 3.0])
    result, env = run_json("quant", "backtest", "bad")
    assert result.exit_code == 15 and "positive equity" in env["error"]["message"]
    outside = tmp_path_factory.mktemp("outside")
    make_backtest(outside)
    result, env = run_json("quant", "backtest", str(outside))
    assert result.exit_code == 15 and "inside the repository" in env["error"]["message"]


def test_sdk_quant_methods(repo):
    from python.av_sdk import Repo, SDKError

    write_csv(repo / "r.csv", ret=[0.01, -0.02, 0.03, 0.01, -0.01, 0.02])
    make_backtest(repo / "bt")
    with Repo(repo) as r:
        out = r.quant_metrics("r.csv", returns_col="ret", record=True)
        assert out["committed"] and out["metrics"]["n"] == 6 and out["recorded_metrics"]["quant.sharpe"] == out["metrics"]["sharpe"]
        result = r.quant_backtest("bt", name="sdk-bt")
        assert result["committed"] and result["name"] == "sdk-bt" and result["metrics"]["n"] == 249
        with pytest.raises(SDKError) as caught:
            r.quant_metrics("r.csv", returns_col="missing")
        assert caught.value.code == "validation"
        with pytest.raises(SDKError):
            r.quant_backtest("nope-dir-that-has-no-equity")
