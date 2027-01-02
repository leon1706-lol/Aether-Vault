"""repro: state capture without numpy/torch, a fake torch with CUDA, and the re-run comparison failure modes."""
import json
import subprocess
import sys
import types

import pytest
from click.testing import CliRunner

from python.av_areas.runs.service import repro_state
from python.av_areas.runs.command import repro as cmd_repro
from python.av_areas.runs.service import repro as repro_service
from python.av_cli.main import cli

np = pytest.importorskip("numpy")


def av(*args):
    return CliRunner().invoke(cli, list(args))


def fake_torch(cuda=True, autocast=True):
    state = np.arange(4, dtype="uint8")

    class Tensor:
        def __init__(self, data):
            self.data = data

        def numpy(self):
            return self.data

    calls = []

    def autocast_enabled(device=None):
        if not autocast or device is None:
            raise TypeError("no device argument")
        return False

    backends = types.SimpleNamespace(cudnn=types.SimpleNamespace(deterministic=False, benchmark=False, allow_tf32=True),
                                     cuda=types.SimpleNamespace(matmul=types.SimpleNamespace(allow_tf32=False)))
    module = types.SimpleNamespace(
        __version__="2.0", float32=object(), get_default_dtype=lambda: "torch.float32",
        get_float32_matmul_precision=lambda: "high", are_deterministic_algorithms_enabled=lambda: False,
        is_autocast_enabled=autocast_enabled, backends=backends, get_rng_state=lambda: Tensor(state),
        cuda=types.SimpleNamespace(is_available=lambda: cuda, is_initialized=lambda: cuda,
                                   get_rng_state_all=lambda: [Tensor(state)],
                                   set_rng_state_all=lambda states: calls.append(("cuda", len(states)))),
        set_default_dtype=lambda dtype: calls.append(("dtype", dtype)),
        set_float32_matmul_precision=lambda value: calls.append(("matmul", value)),
        use_deterministic_algorithms=lambda value: calls.append(("det", value)),
        set_rng_state=lambda tensor: calls.append(("cpu", None)),
        from_numpy=lambda array: array,
    )
    return module, calls


def test_capture_and_restore_without_numpy_or_torch(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    monkeypatch.setitem(sys.modules, "torch", None)
    state = repro_state.capture()
    assert "numpy_random" not in state and "torch" not in state
    state["numpy_random"] = {"kind": "MT19937", "keys": "", "pos": 0, "has_gauss": 0, "cached_gaussian": 0.0}
    assert repro_state.restore(state) == {"restored": ["python"]}


def test_a_torch_without_the_autocast_device_argument_is_described_partially(monkeypatch):
    module, _ = fake_torch(autocast=False)
    monkeypatch.setitem(sys.modules, "torch", module)
    facts = repro_state.precision_facts()
    assert facts["torch"]["cpu_autocast"] is None and facts["torch"]["cuda_autocast"] is None


def test_torch_state_round_trips_including_cuda(monkeypatch):
    module, calls = fake_torch()
    monkeypatch.setitem(sys.modules, "torch", module)
    state = repro_state.capture()
    assert len(state["torch_random"]["cuda"]) == 1
    module.float32 = "float32"
    assert repro_state.restore(state)["restored"] == ["python", "numpy", "torch-flags", "torch-cpu", "torch-cuda"]
    assert ("cuda", 1) in calls and ("det", False) in calls


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    assert av("init", "--mode", "local", "--yes", "--no-repl").exit_code == 0
    return tmp_path


def test_capture_text_output_and_recipe(repo):
    out = av("repro", "capture", "--run", "r1", "--cmd", "python -c pass", "--outputs", "out/*.npz").output
    assert "Captured numerics state for r1" in out
    saved = json.loads(repro_service._repro_file(repo, "r1").read_text())
    assert saved["recipe"] == {"command": "python -c pass", "outputs": ["out/*.npz"]}


def test_array_files_compare_by_name_and_skip_unreadable_arrays(tmp_path):
    a, b, c = tmp_path / "a.npz", tmp_path / "b.npz", tmp_path / "c.npz"
    np.savez(a, x=np.arange(3.0))
    np.savez(b, y=np.arange(3.0))
    np.savez(c, x=np.arange(3.0))
    assert repro_service._compare_file(str(a), str(b), 1e-6, 0.0) == {"ok": False, "reason": "array names differ"}
    assert repro_service._compare_file(str(a), str(c), 1e-6, 0.0)["ok"] is True


def test_unreadable_array_container_falls_back_to_a_byte_digest(tmp_path, monkeypatch):
    from python.av_engine.sci import formats

    a, b = tmp_path / "a.npz", tmp_path / "b.npz"
    a.write_bytes(b"same")
    b.write_bytes(b"same")
    monkeypatch.setattr(formats, "open_container", lambda *args: (_ for _ in ()).throw(formats.SciError("broken")))
    monkeypatch.setattr(formats, "detect", lambda path: "npz")
    assert repro_service._compare_file(str(a), str(b), 1e-6, 0.0)["ok"] is True


def test_check_run_failure_modes(repo, monkeypatch):
    ReproError = cmd_repro.ReproError
    run_dir = repo / "out"
    run_dir.mkdir()
    (run_dir / "f.txt").write_text("1")
    with pytest.raises(ReproError, match="no command to re-run"):
        cmd_repro.check_run(repo, "ghost")
    with pytest.raises(ReproError, match="nothing to compare"):
        cmd_repro.check_run(repo, "ghost", command="python -c pass")

    def broken(*a, **k):
        raise OSError("not executable")

    monkeypatch.setattr(subprocess, "run", broken)
    with pytest.raises(ReproError, match="could not re-run"):
        cmd_repro.check_run(repo, "ghost", command="python -c pass", outputs=["out/f.txt"])
    monkeypatch.undo()
    monkeypatch.setattr("python.av_engine.client.VaultClient.server_available", lambda self: False)
    with pytest.raises(ReproError, match="re-run exited"):
        cmd_repro.check_run(repo, "ghost", command=f'"{sys.executable}" -c "import sys; sys.exit(3)"', outputs=["out/f.txt"])
    script = repo / "rm.py"
    script.write_text("import pathlib; pathlib.Path('out/f.txt').unlink()")
    with pytest.raises(ReproError, match="did not reproduce: out/f.txt") as failure:
        cmd_repro.check_run(repo, "ghost", command=f'"{sys.executable}" rm.py', outputs=["out/f.txt"])
    assert failure.value.args[0].startswith("run ghost")


def test_check_run_compares_non_numeric_metrics(repo, monkeypatch):
    from python.av_areas.runs.service import sweeps
    from python.av_areas.runs.service import runtable

    monkeypatch.setattr(runtable, "run_metrics", lambda root, run_id: ({"label": "a", "loss__unit": "x", "n": None}, "test"))
    monkeypatch.setattr(sweeps, "_read_trial_metrics", lambda root, trial_dir, run: {"label": "a", "n": None})
    with pytest.raises(cmd_repro.ReproError, match="did not reproduce: n") as failure:
        cmd_repro.check_run(repo, "r", command=f'"{sys.executable}" -c pass')
    assert {r["metric"]: r["ok"] for r in failure.value.data["metrics"]} == {"label": True, "n": False}
