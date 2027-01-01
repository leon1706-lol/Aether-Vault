"""Domain heads (quant/physics/aero/math): human-readable output, recording messages and OSError reporting."""
import json

import pytest
from click.testing import CliRunner

np = pytest.importorskip("numpy")

from python.av_cli import cmd_aero, cmd_math, cmd_physics, cmd_quant  # noqa: E402
from python.av_cli.main import cli  # noqa: E402


def run(*args):
    return CliRunner().invoke(cli, list(args))


def write_csv(path, **columns):
    names = list(columns)
    rows = zip(*[columns[n] for n in names])
    path.write_text(",".join(names) + "\n" + "\n".join(",".join(str(v) for v in row) for row in rows) + "\n", encoding="utf-8")
    return str(path)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert run("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


@pytest.mark.parametrize("science", [cmd_quant.science, cmd_physics.science, cmd_math.science])
def test_filesystem_errors_become_validation_errors(science):
    def broken():
        raise OSError("disk unreadable")

    with pytest.raises(SystemExit) as stop:
        science(broken)
    assert stop.value.code == 15


def test_quant_metrics_recording_message_and_cv_commit_text(repo, monkeypatch):
    data = write_csv(repo / "r.csv", ret=[0.01, -0.02, 0.015, 0.03, -0.005, 0.02])
    out = run("quant", "metrics", data, "--returns-col", "ret", "--record").output
    assert "Recorded as commit" in out
    with monkeypatch.context() as scoped:
        scoped.setattr(cmd_quant, "record_result", lambda *a, **k: None)
        assert "Recorded (nothing changed)" in run("quant", "metrics", data, "--returns-col", "ret", "--record").output
    times = write_csv(repo / "t.csv", t=[f"2024-01-{i + 1:02d}" for i in range(10)])
    out = run("quant", "cv", "--times", times, "--time-col", "t", "--n-splits", "2", "--commit").output
    assert "fold 0" in out and "and committed it as" in out


def test_quant_dsr_inputs_and_text_output(repo):
    assert run("quant", "dsr", "--pbo").exit_code == 15
    sharpes = repo / "s.json"
    sharpes.write_text(json.dumps({"sharpes": [0.5, 1.2, 0.8, 0.3]}))
    assert "--pbo needs" in run("quant", "dsr", "--pbo", "--sharpes", str(sharpes)).output
    out = run("quant", "dsr", "--sharpes", str(sharpes), "--obs", "250").output
    assert "DSR" in out
    csv = write_csv(repo / "s.csv", sr=[0.5, 1.2, 0.8, 0.3])
    assert "DSR" in run("quant", "dsr", "--sharpes", csv, "--sharpes-col", "sr", "--obs", "250").output
    rng = np.random.default_rng(0)
    matrix = write_csv(repo / "m.csv", **{f"s{i}": list(rng.normal(size=64)) for i in range(4)})
    out = run("quant", "dsr", "--pbo", "--returns-matrix", matrix, "--pbo-splits", "4").output
    assert "PBO" in out


def test_physics_validate_text_and_recording(repo, monkeypatch):
    pred, ref = repo / "p.npz", repo / "r.npz"
    np.savez(pred, u=np.arange(5.0))
    np.savez(ref, u=np.arange(5.0))
    assert "within tol" in run("physics", "validate", "--pred", str(pred), "--ref", str(ref)).output
    assert "Recorded as commit" in run("physics", "validate", "--pred", str(pred), "--ref", str(ref), "--record").output
    monkeypatch.setattr(cmd_physics, "record_result", lambda *a, **k: None)
    assert "Recorded (nothing changed)" in run("physics", "validate", "--pred", str(pred), "--ref", str(ref), "--record").output


def test_physics_uq_text_rows_and_recording(repo):
    rng = np.random.default_rng(1)
    samples = repo / "samples.npz"
    np.savez(samples, u=rng.normal(size=(20, 50)))
    truth = repo / "truth.npz"
    np.savez(truth, u=rng.normal(size=50))
    out = run("physics", "uq", "--samples", str(samples), "--truth", str(truth)).output
    assert "coverage" in out and "crps" in out
    assert run("physics", "uq", "--samples", str(samples), "--truth", str(truth), "--record").exit_code == 0


def test_aero_text_output_and_number_detection(repo):
    out = run("aero", "nondim", "--velocity", "100", "--length", "1", "--altitude", "0", "--mean-free-path", "6.6e-8 m").output
    assert "Reynolds" in out and "Knudsen" in out
    assert cmd_aero._bare("12") is True and cmd_aero._bare("12 m") is False
