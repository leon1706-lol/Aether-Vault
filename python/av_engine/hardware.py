"""What a machine can do: the probes behind `av hardware show|verify|profile`, and how AV runs a program to ask it.
Pure logic, nothing here prints; every probe can be injected, so tests run without a GPU."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

GIB = 1 << 30

Runner = Callable[..., "tuple[int, str]"]


def run_capture(command: Sequence[str], cwd: Path | str | None = None, timeout: float | None = None) -> tuple[int, str]:
    """(exit code, stdout+stderr); (127, "") when the program does not exist."""
    try:
        done = subprocess.run(list(command), cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout)
    except (FileNotFoundError, NotADirectoryError):
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    return done.returncode, (done.stdout or "") + (done.stderr if done.returncode else "")


# ---------------------------------------------------------------------------
# hardware
# ---------------------------------------------------------------------------

WORKSTATION_RAM_GB = 24.0
LOWMEM_RAM_GB = 6.0
MIN_DRIVER_MAJOR = 595  # CUDA 13.2 torch builds, as aether-quant's setup script requires


def torch_facts(torch_module: Any = None) -> dict[str, Any]:
    """What torch can do here: its build, a visible CUDA device, and the GPU architectures
    it was compiled for."""
    if torch_module is None:
        try:
            import torch as torch_module
        except ImportError:
            return {"installed": False}
    torch = torch_module
    available = bool(torch.cuda.is_available())
    facts: dict[str, Any] = {"installed": True, "version": str(torch.__version__),
                             "cuda_build": getattr(torch.version, "cuda", None), "cuda_available": available,
                             "arch_list": list(torch.cuda.get_arch_list())}
    if available:
        major, minor = torch.cuda.get_device_capability(0)
        facts.update(device=torch.cuda.get_device_name(0), capability=f"{major}.{minor}",
                     vram_gb=round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1))
    return facts


def cpu_facts(run: Runner = run_capture, *, windows: bool | None = None) -> dict[str, Any]:
    """CPU name with logical and physical core counts (Windows: CIM; elsewhere half the logical count)."""
    logical = os.cpu_count() or 1
    name, physical = platform.processor() or "unknown", None
    if sys.platform == "win32" if windows is None else windows:
        code, out = run(["powershell", "-NoProfile", "-Command",
                         "Get-CimInstance Win32_Processor | ForEach-Object { $_.Name + '|' + $_.NumberOfCores }"],
                        timeout=20)
        rows = [l.strip().split("|") for l in out.splitlines() if "|" in l] if code == 0 else []
        if rows and all(r[1].strip().isdigit() for r in rows):
            name, physical = rows[0][0].strip(), sum(int(r[1]) for r in rows)
    return {"name": name, "logical": logical, "physical": int(physical) if physical else max(1, logical // 2)}


def gpu_facts(run: Runner = run_capture) -> dict[str, Any] | None:
    """The first NVIDIA GPU `nvidia-smi` lists, or None without a driver or device."""
    code, out = run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap",
                     "--format=csv,noheader"], timeout=20)
    line = out.strip().splitlines()[0] if code == 0 and out.strip() else ""
    parts = [p.strip() for p in line.split(",")]
    if len(parts) != 4:
        return None
    mem = re.match(r"([\d.]+)\s*MiB", parts[1])
    return {"name": parts[0], "vram_gb": round(float(mem.group(1)) * (1 << 20) / 1e9, 1) if mem else None,
            "driver": parts[2], "capability": parts[3]}


def docker_facts(which: Callable[[str], str | None] = shutil.which, run: Runner = run_capture) -> dict[str, Any]:
    if not which("docker"):
        return {"present": False, "running": False, "memory_gb": None}
    code, out = run(["docker", "info", "--format", "{{.MemTotal}}"], timeout=25)
    digits = out.strip().splitlines()[-1].strip() if code == 0 and out.strip() else ""
    return {"present": True, "running": code == 0, "memory_gb": round(int(digits) / 1e9, 1) if digits.isdigit() else None}


def total_ram_gb() -> float | None:
    from av_engine import sysres

    mb = sysres.snapshot().get("total_ram_mb")
    return round(mb / 1024, 1) if mb else None


def sha_backends() -> dict[str, Any]:
    """The native SHA-256 backend in use and whether the SHA extensions kernel can be selected."""
    try:
        from av_engine.threads import _get_aether_core

        core = _get_aether_core()
    except Exception:
        core = None
    if core is None or not hasattr(core, "hash_backend"):
        return {"available": False, "active": None}
    return {"available": True, "active": core.hash_backend()}


def tls_backend() -> str | None:
    """What secures the native transfers over https (the OpenSSL build reports its version)."""
    from av_engine.threads import _get_aether_core

    core = _get_aether_core()
    return core.tls_backend() if core is not None and hasattr(core, "tls_backend") else None


def default_probes() -> dict[str, Callable[..., Any]]:
    wsl = Path.home() / ".wslconfig"
    return {"cpu": cpu_facts, "gpu": gpu_facts, "torch": torch_facts, "docker": docker_facts, "ram_gb": total_ram_gb,
            "sha": sha_backends, "tls": tls_backend,
            "wslconfig": lambda: wsl.read_text(encoding="utf-8", errors="replace") if wsl.is_file() else None}


def detect_hardware(probes: Mapping[str, Callable[..., Any]] | None = None) -> dict[str, Any]:
    """Everything `av hardware show` reports, as one JSON-safe dict."""
    from av_engine import perfprofile

    probes = {**default_probes(), **(probes or {})}
    cpu, ram = probes["cpu"](), probes["ram_gb"]()
    return {"os": platform.platform(), "python": platform.python_version(), "cpu": cpu, "ram_gb": ram,
            "gpu": probes["gpu"](), "torch": probes["torch"](), "docker": probes["docker"](),
            "wslconfig": probes["wslconfig"](), "sha": probes["sha"](), "tls": probes["tls"](),
            "profile_active": perfprofile.active_profile_name()}


def hardware_class(hardware: Mapping[str, Any]) -> str:
    """The profile this box suits: workstation (>= 24 GB RAM and a GPU torch can use), lowmem
    (under 6 GB RAM), else default. Same names as `perfprofile.PROFILE_NAMES`."""
    ram = hardware.get("ram_gb")
    if ram is not None and ram < LOWMEM_RAM_GB:
        return "lowmem"
    if ram is not None and ram >= WORKSTATION_RAM_GB and hardware.get("gpu") and (hardware.get("torch") or {}).get("cuda_available"):
        return "workstation"
    return "default"


def hardware_hints(hardware: Mapping[str, Any]) -> list[str]:
    """One line per gap between this machine and a working workstation setup."""
    hints: list[str] = []
    gpu, torch = hardware.get("gpu"), hardware.get("torch") or {}
    cap = str(gpu["capability"]).replace(".", "") if gpu else ""
    if gpu and not torch.get("installed"):
        hints.append("a GPU is present but torch is not installed: pip install torch --index-url https://download.pytorch.org/whl/cu132")
    elif gpu and not torch.get("cuda_build"):
        hints.append("a GPU is present but this torch is a CPU build: reinstall from https://download.pytorch.org/whl/cu132")
    elif gpu and not torch.get("cuda_available"):
        hints.append("torch has CUDA but sees no device: update the NVIDIA driver and restart")
    elif gpu and f"sm_{cap}" not in torch.get("arch_list", []) and f"compute_{cap}" not in torch.get("arch_list", []):
        hints.append(f"torch's arch list {torch.get('arch_list')} lacks sm_{cap}: this torch is too old for the GPU")
    if gpu:
        major = str(gpu["driver"]).split(".")[0]
        if major.isdigit() and int(major) < MIN_DRIVER_MAJOR:
            hints.append(f"NVIDIA driver {gpu['driver']} is older than R{MIN_DRIVER_MAJOR}: CUDA 13.2 torch builds want a newer driver")
    else:
        hints.append("no NVIDIA GPU found (nvidia-smi): GPU options stay off")
    docker = hardware.get("docker") or {}
    if docker.get("present") and docker.get("memory_gb") is not None and docker["memory_gb"] < 8 and hardware_class(hardware) == "workstation":
        hints.append(f"Docker has {docker['memory_gb']} GB: raise it in %USERPROFILE%\\.wslconfig ([wsl2] memory=16GB)")
    cls = hardware_class(hardware)
    if cls != hardware.get("profile_active"):
        hints.append(f"this machine suits the '{cls}' profile (active: {hardware.get('profile_active')}): av hardware profile --set {cls}")
    return hints


def render_hardware(hardware: Mapping[str, Any]) -> str:
    cpu, gpu, torch, docker = hardware["cpu"], hardware.get("gpu"), hardware.get("torch") or {}, hardware.get("docker") or {}
    gpu_line = "none"
    if gpu:
        gpu_line = f"{gpu['name']}, {gpu['vram_gb']} GB, driver {gpu['driver']}, sm_{str(gpu['capability']).replace('.', '')}"
    torch_line = "not installed"
    if torch.get("installed"):
        torch_line = f"{torch['version']} (CUDA build {torch['cuda_build']}, {'sees a GPU' if torch['cuda_available'] else 'no GPU visible'})"
    docker_line = "absent" if not docker.get("present") else (f"running, {docker['memory_gb']} GB" if docker["running"] else "not running")
    sha = hardware.get("sha") or {}
    lines = [f"class:   {hardware_class(hardware)}   (active profile: {hardware['profile_active']})",
             f"os:      {hardware['os']}  python {hardware['python']}",
             f"cpu:     {cpu['name']} ({cpu['physical']} cores, {cpu['logical']} threads)",
             f"ram:     {hardware['ram_gb']} GB", f"gpu:     {gpu_line}", f"torch:   {torch_line}",
             f"docker:  {docker_line}", f"sha-256: {sha.get('active') if sha.get('available') else 'native core not loaded'}",
             f"tls:     {hardware.get('tls') or 'native core not loaded'}"]
    return "\n".join(lines + [f"hint:    {h}" for h in hardware_hints(hardware)])


def _result(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def verify_sha_backends(size_mb: int = 64) -> dict[str, str]:
    """Every selectable SHA-256 backend hashes the same random buffer to hashlib's digest."""
    import time

    try:
        from av_engine.threads import _get_aether_core

        core = _get_aether_core()
    except Exception:
        core = None
    if core is None or not hasattr(core, "set_hash_backend"):
        return _result("sha-256 backends", "skip", "the native core is not loaded")
    data = os.urandom(size_mb << 20)
    want = hashlib.sha256(data).hexdigest()
    notes, bad = [], []
    original = core.hash_backend()
    try:
        for name in ("scalar", "sha-ni", "arm-sha2"):
            if not core.set_hash_backend(name):
                notes.append(f"{name}: not usable on this CPU")
                continue
            start = time.perf_counter()
            got = core.hash_bytes(data)
            took = time.perf_counter() - start
            if got != want:
                bad.append(name)
            notes.append(f"{name}: {'ok' if got == want else 'WRONG DIGEST'} {size_mb / took:,.0f} MB/s")
    finally:
        core.set_hash_backend(original if original in ("scalar", "sha-ni", "arm-sha2") else "auto")
    return _result("sha-256 backends", "fail" if bad else "ok", "; ".join(notes))


def verify_hardware(*, cpu_only: bool = False, quick: bool = False, torch_module: Any = None) -> list[dict[str, str]]:
    """The arrival proof: native SHA backends, then (unless `cpu_only`) CUDA visibility,
    architecture, a matmul against the CPU, and a bf16 autocast step."""
    checks = [verify_sha_backends(8 if quick else 64)]
    try:
        from av_engine.sci import arrays  # noqa: F401
        checks.append(_verify_array_compare(torch_module, cpu_only))
    except ImportError:
        checks.append(_result("array compare", "skip", "the sci extra is not installed (pip install aether-vault[sci])"))
    if cpu_only:
        checks.append(_result("cuda", "skip", "--cpu-only"))
        return checks
    facts = torch_facts(torch_module)
    if not facts.get("installed"):
        checks.append(_result("cuda", "skip", "torch is not installed"))
        return checks
    if not facts["cuda_available"]:
        # No NVIDIA GPU at all is a CPU-only machine, not a broken one.
        broken = gpu_facts() is not None
        checks.append(_result("cuda", "fail" if broken else "skip",
                              "an NVIDIA GPU is present but torch sees no CUDA device" if broken else "no NVIDIA GPU on this machine"))
        return checks
    cap = facts["capability"].replace(".", "")
    in_list = f"sm_{cap}" in facts["arch_list"] or f"compute_{cap}" in facts["arch_list"]
    checks.append(_result("cuda", "ok" if in_list else "fail",
                          f"{facts['device']} sm_{cap}, {facts['vram_gb']} GB" + ("" if in_list else f"; torch lacks sm_{cap}")))
    import torch

    n = 1024 if quick else 2048
    gen = torch.Generator().manual_seed(0)
    a, b = torch.randn(n, n, generator=gen), torch.randn(n, n, generator=gen)
    torch.backends.cuda.matmul.allow_tf32 = False
    want = a @ b
    got = (a.cuda() @ b.cuda()).cpu()
    ok = bool(torch.allclose(got, want, rtol=1e-3, atol=1e-2))
    checks.append(_result(f"matmul {n}x{n}", "ok" if ok else "fail", f"max abs diff {float((got - want).abs().max()):.2e}"))
    try:
        layer = torch.nn.Linear(256, 256).cuda()
        x = torch.randn(64, 256, device="cuda")
        with torch.autocast("cuda", dtype=torch.bfloat16):
            loss = layer(x).float().pow(2).mean()
        loss.backward()
        finite = bool(torch.isfinite(layer.weight.grad).all())
        checks.append(_result("bf16 autocast", "ok" if finite else "fail", f"loss {loss.item():.4f}"))
    except Exception as error:  # a driver/arch fault surfaces as a RuntimeError of several kinds
        checks.append(_result("bf16 autocast", "fail", str(error)[:160]))
    return checks


def _verify_array_compare(torch_module: Any, cpu_only: bool) -> dict[str, str]:
    import numpy as np

    from av_engine.sci import arrays, device as sci_device

    rng = np.random.default_rng(0)
    a = rng.standard_normal((256, 256)).astype("float32")
    b = a + 1e-6
    want = arrays.compare(a, b, rtol=1e-4, atol=1e-5, device="cpu")  # a 1e-6 shift: inside atol, so allclose must hold
    if cpu_only or not sci_device.cuda_usable():
        return _result("array compare", "ok" if want["allclose"] else "fail", "cpu")
    got = arrays.compare(a, b, rtol=1e-4, atol=1e-5, device="cuda")
    same = got["allclose"] == want["allclose"] and abs(got["max_abs"] - want["max_abs"]) < 1e-6
    return _result("array compare", "ok" if same else "fail", f"cpu max_abs {want['max_abs']:.2e}, cuda {got['max_abs']:.2e}")


def hardware_report_path(home: Path | None = None) -> Path:
    import socket

    return (home or Path.home()) / ".aether-vault" / "hardware" / f"{socket.gethostname()}-verify.json"
