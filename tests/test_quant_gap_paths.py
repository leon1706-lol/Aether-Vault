"""quant domain: input errors, the pyarrow-free csv reader, audit/ic edge cases and backtest recording failures."""
import sys

import pytest

np = pytest.importorskip("numpy")

from python.av_areas.research.service import quant  # noqa: E402
from python.av_engine.sci.formats import MissingExtra, SciError  # noqa: E402
from _engine_patch import patch_engine  # noqa: E402


def test_missing_numpy_is_reported_as_a_missing_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    with pytest.raises(MissingExtra):
        quant._np()


def test_frequency_validation():
    assert quant.periods_per_year("52") == 52
    with pytest.raises(SciError, match="at least 1"):
        quant.periods_per_year("0")


def test_read_columns_rejects_bad_inputs(tmp_path):
    with pytest.raises(SciError, match="no such file"):
        quant.read_columns(str(tmp_path / "none.csv"))
    odd = tmp_path / "t.txt"
    odd.write_text("x")
    with pytest.raises(SciError, match="expected a .csv"):
        quant.read_columns(str(odd))
    bad = tmp_path / "bad.parquet"
    bad.write_bytes(b"not parquet")
    with pytest.raises(SciError, match="cannot read"):
        quant.read_columns(str(bad))


def test_without_pyarrow_csv_still_reads_and_parquet_asks_for_the_extra(tmp_path, monkeypatch):
    for name in ("pyarrow", "pyarrow.csv", "pyarrow.feather", "pyarrow.parquet"):
        monkeypatch.setitem(sys.modules, name, None)
    csv_path = tmp_path / "t.csv"
    csv_path.write_text("a,when,tag\n1,2024-01-01,x\n2.5,2024-01-02,y\n3,2024-01-03\n")
    cols = quant.read_columns(str(csv_path))
    assert list(cols["a"]) == [1.0, 2.5, 3.0]
    assert cols["when"].dtype.kind == "M"
    assert cols["tag"].dtype == object
    parquet = tmp_path / "t.parquet"
    parquet.write_bytes(b"")
    with pytest.raises(MissingExtra):
        quant.read_columns(str(parquet))
    short = tmp_path / "short.csv"
    short.write_text("a,b\n")
    with pytest.raises(SciError, match="header and at least one row"):
        quant.read_columns(str(short))


def test_ic_needs_a_group_with_enough_varying_rows():
    signal = np.array([1.0, 2.0, 1.0, 2.0])
    groups = np.array(["a", "a", "b", "b"])
    with pytest.raises(SciError, match="no group"):
        quant.ic_stats(signal, signal, groups)


def test_positions_must_be_a_column():
    with pytest.raises(SciError, match="positions"):
        quant.perf_metrics(np.array([0.01, -0.02, 0.03]), periods=252, positions=np.array([1.0]))


def audit(features, labels, **kw):
    args = dict(time_col="t", feature_time_col=None, label_col="y", label_time_col=None, key_col=None,
                max_corr=0.99, paths=("f.csv", "l.csv"))
    args.update(kw)
    return quant.leakage_audit(features, labels, **args)


def test_leakage_audit_error_paths():
    t = np.arange(5)
    feats = {"t": t, "x": np.arange(5.0)}
    labels = {"t": t, "y": np.arange(5.0)}
    with pytest.raises(SciError, match="no column 't'"):
        audit({"x": t}, labels)
    with pytest.raises(SciError, match="must be a column of both"):
        audit(feats, labels, key_col="k")
    with pytest.raises(SciError, match="no feature row matches"):
        audit(feats, {"t": t + 100, "y": np.arange(5.0)})
    with pytest.raises(SciError, match="matched by position"):
        audit(feats, {"y": np.arange(3.0)})
    with pytest.raises(SciError, match="no column 'ft'"):
        audit(feats, labels, feature_time_col="ft")
    with pytest.raises(SciError, match="no column 'lt'"):
        audit(feats, labels, label_time_col="lt")
    with pytest.raises(SciError, match="ends before"):
        audit(feats, {**labels, "lt": t - 1}, label_time_col="lt")
    with pytest.raises(SciError, match="no label column"):
        audit(feats, {"t": t, "z": t})
    positional = audit(feats, {"y": np.arange(5.0)})
    assert positional["rows_matched"] == 5


def test_ranges_of_an_empty_mask_is_empty():
    assert quant._ranges(np.array([False, False])) == []


def test_find_resolves_explicit_names_against_each_base(tmp_path, monkeypatch):
    directory = tmp_path / "bt"
    directory.mkdir()
    (directory / "eq.csv").write_text("x\n")
    monkeypatch.chdir(tmp_path)
    assert quant._find(tmp_path, directory, "eq.csv", (), ()) == directory / "eq.csv"
    assert quant._find(tmp_path, directory, "missing.csv", (), ()) is None
    absolute = quant._find(tmp_path, directory, str(directory / "eq.csv"), (), ())
    assert absolute == directory / "eq.csv"
    assert quant._find(tmp_path, directory, None, ("eq",), (".csv",)) == directory / "eq.csv"


def test_backtest_input_errors_and_failed_commit_closes_the_run(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from python.av_cli.main import cli

    monkeypatch.chdir(tmp_path)
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    bt = tmp_path / "bt"
    bt.mkdir()
    kw = dict(equity_file=None, trades_file=None, config_file=None, data_ref=None, name=None,
              freq="daily", rf=0.0, equity_col="equity")
    with pytest.raises(SciError, match="inside the repository"):
        quant.run_backtest(tmp_path, tmp_path.parent, **kw)
    with pytest.raises(SciError, match="no equity file"):
        quant.run_backtest(tmp_path, bt, **kw)
    (bt / "equity.csv").write_text("equity\n1\n-1\n2\n")
    with pytest.raises(SciError, match="positive equity"):
        quant.run_backtest(tmp_path, bt, **kw)
    (bt / "equity.csv").write_text("other\n1\n2\n")
    with pytest.raises(SciError, match="no 'equity' column"):
        quant.run_backtest(tmp_path, bt, **kw)
    (bt / "equity.csv").write_text("equity\n1\n1.1\n1.2\n1.1\n")

    closed = []
    import python.av_areas.runs.service.sweeps as sweeps

    monkeypatch.setattr(sweeps, "_finish_remote", lambda root, rid, ok, metrics: closed.append(ok))
    patch_engine(monkeypatch, "commit_scoped_paths", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        quant.run_backtest(tmp_path, bt, **kw)
    assert closed == [False]
