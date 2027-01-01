"""machine.py: process failures, registry backup, FAT guards, import problems, and the CUDA self-test on a fake torch."""
import json
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from python.av_engine import hardware, machine
from python.av_engine.machine import TransferError
from _engine_patch import patch_engine  # noqa: E402


def test_run_capture_failure_codes(monkeypatch):
    def boom(exc):
        def run(*a, **k):
            raise exc
        return run

    monkeypatch.setattr(subprocess, "run", boom(NotADirectoryError()))
    assert machine.run_capture(["x"]) == (127, "")
    monkeypatch.setattr(subprocess, "run", boom(subprocess.TimeoutExpired("x", 1)))
    assert machine.run_capture(["x"]) == (124, "")


def test_filesystem_type_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    assert machine.filesystem_type(tmp_path) is None


def fake_windows_fs(monkeypatch, ok, label):
    import ctypes

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=types.SimpleNamespace(
        GetVolumeInformationW=_Fn(ok, label))), raising=False)


class _Fn:
    def __init__(self, ok, label):
        self.ok, self.label = ok, label

    def __setattr__(self, k, v):
        object.__setattr__(self, k, v)

    def __call__(self, root, a, b, c, d, e, name, size):
        name.value = self.label
        return self.ok


def test_filesystem_type_reads_label_or_none(monkeypatch, tmp_path):
    fake_windows_fs(monkeypatch, True, "exFAT")
    assert machine.filesystem_type(tmp_path) == "exFAT"
    fake_windows_fs(monkeypatch, False, "x")
    assert machine.filesystem_type(tmp_path) is None
    fake_windows_fs(monkeypatch, True, "")
    assert machine.filesystem_type(tmp_path) is None
    monkeypatch.setattr(machine.Path, "resolve", lambda self: (_ for _ in ()).throw(RuntimeError()))
    assert machine.filesystem_type(tmp_path) is None


def test_walk_missing_folder_and_claude_keys(tmp_path):
    assert machine._walk(tmp_path / "none") == []
    assert machine.claude_keys_for(tmp_path, "k") == []
    (tmp_path / "projects" / "KEY").mkdir(parents=True)
    (tmp_path / "projects" / "afile").write_text("x")
    assert machine.claude_keys_for(tmp_path, "key") == ["KEY"]


def scripted(answers):
    def run(command, cwd=None, timeout=None):
        for key, value in answers.items():
            if key in " ".join(command):
                return value
        return 0, ""

    return run


def test_list_untracked_failure(tmp_path):
    with pytest.raises(TransferError, match="failed"):
        machine.list_untracked(tmp_path, scripted({"ls-files": (1, "fatal")}), allow_dirty=True)


def test_plan_warns_about_extra_worktrees(tmp_path):
    run = scripted({"worktree": (0, "worktree /a\nworktree /b\n"), "ls-files": (0, "")})
    plan = machine.plan_export(tmp_path, run=run, home=tmp_path / "h", include_secrets=False, only=(),
                               allow_dirty=False, include_claude=False)
    assert "extra git worktrees" in plan["warnings"][0] and "/b" in plan["warnings"][0]


def test_registry_backup_outcomes(tmp_path, monkeypatch):
    monkeypatch.setattr(machine.shutil, "which", lambda name: None)
    assert "not on PATH" in machine._registry_backup(tmp_path, scripted({}))["detail"]
    monkeypatch.setattr(machine.shutil, "which", lambda name: "/bin/docker")
    assert "not running" in machine._registry_backup(tmp_path, scripted({"info": (1, "")}))["detail"]
    ok = machine._registry_backup(tmp_path, scripted({}))
    assert ok == {"ok": True, "detail": "backed up to registry/"}
    bad = machine._registry_backup(tmp_path, scripted({"admin": (1, "x" * 300)}))
    assert bad["ok"] is False and bad["detail"].startswith("backup failed")


def export_args(tmp_path, answers, **kw):
    root = tmp_path / "repo"
    root.mkdir(exist_ok=True)
    (root / "a.txt").write_text("hello")
    base = {"status": (0, ""), "ls-files": (0, "a.txt\0"), "worktree": (0, ""), "bundle": (0, ""),
            "rev-parse": (0, "abc\n")}
    base.update(answers)
    dest = tmp_path / "usb"
    dest.mkdir(exist_ok=True)
    return root, dest, dict(run=scripted(base), home=tmp_path / "home", include_claude=False, **kw)


def test_export_error_paths(tmp_path):
    root, dest, kw = export_args(tmp_path, {"status": (1, "fatal: nope")})
    with pytest.raises(TransferError, match="git status failed"):
        machine.export_transfer(root, dest, **kw)
    root, dest, kw = export_args(tmp_path, {"bundle": (1, "boom")})
    with pytest.raises(TransferError, match="git bundle failed"):
        machine.export_transfer(root, dest, **kw)
    root, dest, kw = export_args(tmp_path, {})
    with pytest.raises(TransferError, match="free"):
        machine.export_transfer(root, dest, disk_usage=lambda p: types.SimpleNamespace(free=0), **kw)
    big = root / "big.bin"
    big.write_bytes(b"x")
    kw["run"] = scripted({"status": (0, ""), "ls-files": (0, "a.txt\0big.bin\0"), "worktree": (0, ""),
                          "bundle": (0, ""), "rev-parse": (0, "abc")})
    orig_entries = machine._entries

    def entries(*a, **k):
        rows, skipped = orig_entries(*a, **k)
        for r in rows:
            if r["path"] == "big.bin":
                r["size"] = machine.FAT32_MAX_FILE + 1
        return rows, skipped

    import python.av_engine.machine as m

    m._entries = entries
    try:
        with pytest.raises(TransferError, match="FAT32"):
            machine.export_transfer(root, dest, fs_type=lambda p: "FAT32", **kw)
    finally:
        m._entries = orig_entries


def test_export_rejects_oversized_bundle_on_fat32(tmp_path, monkeypatch):
    root, dest, kw = export_args(tmp_path, {})
    real = Path.stat

    class S:
        st_size = machine.FAT32_MAX_FILE + 1

    def fake_stat(self, *a, **k):
        return S() if self.name == "repo.bundle" else real(self, *a, **k)

    monkeypatch.setattr(Path, "stat", fake_stat)
    with pytest.raises(TransferError, match="4 GiB"):
        machine.export_transfer(root, dest, fs_type=lambda p: "FAT32", **kw)


def test_export_resumes_logs_and_backs_up_registry(tmp_path, monkeypatch):
    root, dest, kw = export_args(tmp_path, {})
    monkeypatch.setattr(machine.shutil, "which", lambda name: "/bin/docker")
    first = machine.export_transfer(root, dest, registry_backup=True, **kw)
    assert first["registry"]["ok"] is True
    logs = []
    again = machine.export_transfer(root, dest, log=logs.append, **kw)
    assert json.loads(Path(again["manifest"]).read_text())["files"][0]["sha256"]
    monkeypatch.setattr(machine, "_walk", lambda folder: [f"f{i}" for i in range(3)])
    assert not logs


def test_export_version_fallback(tmp_path, monkeypatch):
    import python.av_cli._version as v

    monkeypatch.delattr(v, "__version__", raising=False)
    root, dest, kw = export_args(tmp_path, {})
    out = machine.export_transfer(root, dest, **kw)
    assert json.loads(Path(out["manifest"]).read_text())["av_version"] == "dev"


def test_import_problems_and_missing_manifest(tmp_path):
    with pytest.raises(TransferError, match="no manifest.json"):
        machine.import_transfer(tmp_path, tmp_path / "repo", home=tmp_path / "h")
    t = tmp_path / "av-transfer"
    (t / "repo").mkdir(parents=True)
    (t / "repo" / "bad.txt").write_text("changed")
    manifest = {"source_root": "/old", "source_home": "/oldhome", "claude_key": "k",
                "files": [{"path": "bad.txt", "area": "repo", "size": 1, "sha256": "0" * 64},
                          {"path": "gone.txt", "area": "repo", "size": 1, "sha256": "1" * 64}]}
    (t / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(TransferError, match="failed their sha256"):
        machine.import_transfer(tmp_path, tmp_path / "repo2", home=tmp_path / "h")
    report = machine.verify_transfer(t / "manifest.json", tmp_path / "repo2", home=tmp_path / "h")
    assert report["ok"] is False and report["missing"]


# ---- hardware ------------------------------------------------------------------

def test_torch_facts_without_torch(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)
    assert machine.torch_facts() == {"installed": False}


def test_docker_facts_and_ram(monkeypatch):
    assert machine.docker_facts(which=lambda n: None)["present"] is False
    facts = machine.docker_facts(which=lambda n: "/d", run=lambda c, timeout=None: (0, "x\n8000000000\n"))
    assert facts == {"present": True, "running": True, "memory_gb": 8.0}
    from python.av_engine import sysres

    monkeypatch.setattr(sysres, "snapshot", lambda: {"total_ram_mb": 2048})
    assert machine.total_ram_gb() == 2.0


def test_sha_backend_probes(monkeypatch):

    patch_engine(monkeypatch, "_get_aether_core", lambda: None)
    assert machine.sha_backends() == {"available": False, "active": None}
    assert machine.verify_sha_backends(1)["status"] == "skip"
    patch_engine(monkeypatch, "_get_aether_core", lambda: (_ for _ in ()).throw(RuntimeError()))
    assert machine.sha_backends()["available"] is False
    assert machine.verify_sha_backends(1)["status"] == "skip"

    import hashlib

    class Native:
        def __init__(self, wrong=False):
            self.wrong, self.active, self.usable = wrong, "scalar", {"scalar", "sha-ni"}

        def hash_backend(self):
            return self.active

        def set_hash_backend(self, name):
            if name in self.usable or name == "auto":
                self.active = name
                return True
            return False

        def hash_bytes(self, data):
            return "bad" if self.wrong and self.active == "sha-ni" else hashlib.sha256(data).hexdigest()

    patch_engine(monkeypatch, "_get_aether_core", lambda: Native())
    assert machine.sha_backends() == {"available": True, "active": "scalar"}
    good = machine.verify_sha_backends(1)
    assert good["status"] == "ok" and "not usable on this CPU" in good["detail"]
    patch_engine(monkeypatch, "_get_aether_core", lambda: Native(wrong=True))
    assert machine.verify_sha_backends(1)["status"] == "fail"


def test_hardware_class_hints_and_rendering():
    torch_ok = {"installed": True, "cuda_build": "13.2", "cuda_available": True, "arch_list": ["sm_89"],
                "version": "2.9", "device": "d", "capability": "8.9", "vram_gb": 24}
    gpu = {"name": "RTX", "vram_gb": 24, "driver": "590.1", "capability": "8.9"}
    base = {"cpu": {"name": "c", "physical": 4, "logical": 8}, "ram_gb": 32, "gpu": gpu, "torch": torch_ok,
            "docker": {"present": True, "running": True, "memory_gb": 4}, "sha": {"available": False},
            "os": "o", "python": "3.12", "profile_active": "default"}
    hints = machine.hardware_hints(base)
    assert any("older than R595" in h for h in hints) and any("Docker has 4" in h for h in hints)
    assert any("workstation" in h for h in hints)
    assert any("GPU is present but torch is not installed" in h for h in machine.hardware_hints({**base, "torch": {}}))
    assert any("CPU build" in h for h in machine.hardware_hints({**base, "torch": {"installed": True}}))
    nodev = {**torch_ok, "cuda_available": False}
    assert any("sees no device" in h for h in machine.hardware_hints({**base, "torch": nodev}))
    old = {**torch_ok, "arch_list": ["sm_70"]}
    assert any("too old" in h for h in machine.hardware_hints({**base, "torch": old}))
    assert any("no NVIDIA GPU" in h for h in machine.hardware_hints({**base, "gpu": None}))
    assert "sees a GPU" in machine.render_hardware(base)
    assert "no GPU visible" in machine.render_hardware({**base, "torch": nodev})
    assert "not running" in machine.render_hardware({**base, "docker": {"present": True, "running": False}})
    assert "absent" in machine.render_hardware({**base, "docker": {}, "torch": {}, "gpu": None})
    assert machine.hardware_class({**base, "ram_gb": 2}) == "lowmem"
    assert machine.hardware_class(base) == "workstation"


class T(np.ndarray):
    def abs(self): return np.abs(self).view(T)
    def cuda(self): return self
    def cpu(self): return self
    def pow(self, n): return np.power(self, n).view(T)
    def mean(self, *a, **k): return np.asarray(super().mean(*a, **k)).view(T)
    def float(self): return self
    def backward(self): pass
    @property
    def grad(self): return np.ones(3).view(T)
    @property
    def weight(self): return self
    def __call__(self, x): return x


def fake_torch(available=True, close=True, cap="8.9", raises=False):
    def randn(*shape, generator=None, device=None):
        return np.random.default_rng(0).standard_normal(shape).astype("float32").view(T)

    class Linear:
        def __init__(self, a, b): self.weight = types.SimpleNamespace(grad=np.ones(3).view(T))
        def cuda(self): return self
        def __call__(self, x):
            if raises:
                raise RuntimeError("bf16 unsupported")
            return randn(2, 2)

    class Autocast:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

    cuda = types.SimpleNamespace(is_available=lambda: available, get_arch_list=lambda: ["sm_89"],
                                 get_device_capability=lambda i: tuple(int(x) for x in cap.split(".")),
                                 get_device_name=lambda i: "RTX", get_device_properties=lambda i: types.SimpleNamespace(total_memory=24e9),
                                 matmul=None)
    mod = types.SimpleNamespace(
        cuda=cuda, version=types.SimpleNamespace(cuda="13.2"), __version__="2.9",
        Generator=lambda: types.SimpleNamespace(manual_seed=lambda s: None), randn=randn,
        backends=types.SimpleNamespace(cuda=types.SimpleNamespace(matmul=types.SimpleNamespace(allow_tf32=True))),
        allclose=lambda a, b, rtol, atol: close, isfinite=lambda t: np.array([True]).view(T),
        nn=types.SimpleNamespace(Linear=Linear), autocast=Autocast, bfloat16="bf16")
    return mod


def test_verify_hardware_branches(monkeypatch):
    monkeypatch.setattr(hardware, "verify_sha_backends", lambda mb: hardware._result("sha", "ok", ""))
    cpu = hardware.verify_hardware(cpu_only=True)
    assert [c["name"] for c in cpu][-1] == "cuda" and cpu[-1]["detail"] == "--cpu-only"
    monkeypatch.setitem(sys.modules, "torch", None)
    assert hardware.verify_hardware()[-1]["detail"] == "torch is not installed"
    nocuda = fake_torch(available=False)
    monkeypatch.setattr(hardware, "gpu_facts", lambda: None)
    assert hardware.verify_hardware(torch_module=nocuda)[-1]["status"] == "skip"
    monkeypatch.setattr(hardware, "gpu_facts", lambda: {"name": "x"})
    assert hardware.verify_hardware(torch_module=nocuda)[-1]["status"] == "fail"


def test_verify_hardware_full_cuda_run(monkeypatch):
    from python.av_engine.sci import device as sci_device

    monkeypatch.setattr(hardware, "verify_sha_backends", lambda mb: hardware._result("sha", "ok", ""))
    monkeypatch.setattr(sci_device, "_cuda", {"v": False})
    for tm in (fake_torch(), fake_torch(close=False), fake_torch(cap="9.0"), fake_torch(raises=True)):
        monkeypatch.setitem(sys.modules, "torch", tm)
        checks = hardware.verify_hardware(quick=True, torch_module=tm)
        names = [c["name"] for c in checks]
        assert "cuda" in names and any(n.startswith("matmul") for n in names) and "bf16 autocast" in names
        bf16 = next(c for c in checks if c["name"] == "bf16 autocast")
        assert bf16["status"] == ("fail" if "bf16 unsupported" in bf16["detail"] else "ok")
    monkeypatch.setitem(sys.modules, "torch", fake_torch(close=False))
    assert [c for c in hardware.verify_hardware(quick=True, torch_module=sys.modules["torch"]) if c["name"].startswith("matmul")][0]["status"] == "fail"


def test_array_compare_cuda_branch(monkeypatch):
    from python.av_engine.sci import device as sci_device, arrays

    monkeypatch.setattr(sci_device, "cuda_usable", lambda: True)
    monkeypatch.setattr(arrays, "compare", lambda a, b, rtol, atol, device: {"allclose": True, "max_abs": 1e-6})
    assert hardware._verify_array_compare(None, False)["status"] == "ok"
    monkeypatch.setattr(arrays, "compare", lambda a, b, rtol, atol, device: {"allclose": device == "cpu", "max_abs": 1e-6})
    assert hardware._verify_array_compare(None, False)["status"] == "fail"


def test_missing_sci_extra_is_a_skip(monkeypatch):
    monkeypatch.setattr(hardware, "verify_sha_backends", lambda mb: hardware._result("sha", "ok", ""))
    monkeypatch.setitem(sys.modules, "av_engine.sci.arrays", None)
    import builtins

    real = builtins.__import__

    def deny(name, *a, **k):
        if name == "sci" or name.endswith("sci") or (a and a[2] and "arrays" in (a[2] or ())):
            raise ImportError("sci")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", deny)
    checks = hardware.verify_hardware(cpu_only=True)
    monkeypatch.setattr(builtins, "__import__", real)
    assert any(c["status"] == "skip" and "sci extra" in c["detail"] for c in checks)


def test_report_path_uses_host(tmp_path):
    assert machine.hardware_report_path(tmp_path).parent == tmp_path / ".aether-vault" / "hardware"
