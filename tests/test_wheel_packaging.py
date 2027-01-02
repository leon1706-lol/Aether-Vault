"""V1.6.0: `setup.py`'s `WheelWithNativeLauncher` injects the native `av` launcher directly
into the built wheel's `.data/scripts/` directory, bypassing setuptools' `scripts=`/
`build_scripts` mechanism entirely (a real attempt via `scripts=` hard-crashed
`python -m build --wheel` on this toolchain -- see `src/launcher/README.md`). This drives a
REAL `python -m build --wheel` (the same command a release actually runs), not a unit test
of extracted logic -- the whole point is proving the wheel that comes out the other end is
correct, since that's exactly where the crash this replaced was only ever caught by actually
building. Slow (a real build); skips cleanly when the native launcher itself didn't build
(no C++ toolchain available at all).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

_EXE_SUFFIX = ".exe" if sys.platform == "win32" else ""
# Windows PE starts "MZ"; ELF (Linux) starts b"\x7fELF"; Mach-O (macOS) starts with one of a
# few magic numbers depending on architecture/fat-binary-ness.
_MACHO_MAGICS = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca")


def _looks_like_a_real_executable(payload: bytes) -> bool:
    if sys.platform == "win32":
        return payload[:2] == b"MZ"
    if sys.platform == "darwin":
        return payload[:4] in _MACHO_MAGICS
    return payload[:4] == b"\x7fELF"


@pytest.fixture(scope="module")
def built_wheel(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("wheel-packaging-test")
    result = subprocess.run(  # isolation: ok - wheel build, no repo or network
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(out_dir)],
        cwd=str(REPO_ROOT), capture_output=True, timeout=300,
        # A compiler's own diagnostic text (locale-dependent -- e.g. German MSVC warning
        # strings on this project's own dev box) isn't guaranteed valid in the platform's
        # default codepage `text=True` would decode with -- explicit UTF-8 with replacement
        # never raises over build OUTPUT, which this test only inspects for a marker
        # substring, not byte-exact content.
        encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, (
        f"python -m build --wheel failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    wheels = list(out_dir.glob("*.whl"))
    assert len(wheels) == 1, f"expected exactly one wheel, found {wheels}"
    return wheels[0], result.stdout + result.stderr


@pytest.fixture(scope="module")
def native_build_succeeded(built_wheel):
    """Whether BuildExtWithLauncher actually produced a real compiled exe for THIS build --
    as opposed to falling back to the pure-Python shim (see setup.py's own docstring on that
    trade-off). The remaining tests below only make sense for a real binary; module-skip
    them rather than fail when a toolchain genuinely couldn't produce one."""
    _wheel_path, build_output = built_wheel
    return "will be injected into the wheel as the real `av` command" in build_output


def test_build_reports_native_launcher_injection(built_wheel):
    _wheel_path, build_output = built_wheel
    assert "native av launcher: injected as" in build_output, (
        "the build didn't report injecting av into the wheel at all -- "
        "WheelWithNativeLauncher didn't run"
    )


def test_wheel_contains_av_exe_not_a_console_script_stub(built_wheel, native_build_succeeded):
    if not native_build_succeeded:
        pytest.skip("native launcher build fell back to the pure-Python shim on this runner "
                    "-- nothing binary to check here")
    wheel_path, _ = built_wheel
    with zipfile.ZipFile(wheel_path) as z:
        names = z.namelist()
        av_entries = [n for n in names if n.endswith(f".data/scripts/av{_EXE_SUFFIX}")]
        assert len(av_entries) == 1, f"expected exactly one injected av{_EXE_SUFFIX}, found {av_entries}"
        av_exe = av_entries[0]

        info = z.getinfo(av_exe)
        assert info.file_size > 50_000, (
            "the injected av binary is suspiciously small -- looks like a console-script "
            "stub, not the real compiled launcher"
        )
        # Executable bit set (owner/group/other) -- pip's installer only chmods +x a
        # script-scheme file that already carries this in its zip external_attr.
        assert (info.external_attr >> 16) & 0o111, "injected av binary is missing the executable bit"

        payload = z.read(av_exe)
        assert _looks_like_a_real_executable(payload), (
            f"injected av binary doesn't look like a real {sys.platform} executable "
            f"(first bytes: {payload[:8]!r})"
        )


def test_wheel_entry_points_never_register_av(built_wheel):
    """The one invariant the whole mechanism depends on (see pyproject.toml's comment on
    `av-py`): `av` must never ALSO be a console_scripts entry point, or pip's own installer
    silently drops the injected binary in favor of its generated wrapper. True regardless of
    whether the native build itself succeeded this run -- the pure-Python shim fallback
    depends on the exact same invariant."""
    wheel_path, _ = built_wheel
    with zipfile.ZipFile(wheel_path) as z:
        ep_path = next(n for n in z.namelist() if n.endswith(".dist-info/entry_points.txt"))
        content = z.read(ep_path).decode("utf-8")
    assert "av-py" in content
    assert "\nav " not in content and not content.strip().startswith("av ") and "\nav=" not in content


def test_wheel_record_lists_av_with_a_real_hash(built_wheel, native_build_succeeded):
    if not native_build_succeeded:
        pytest.skip("native launcher build fell back to the pure-Python shim on this runner")
    wheel_path, _ = built_wheel
    with zipfile.ZipFile(wheel_path) as z:
        record_path = next(n for n in z.namelist() if n.endswith(".dist-info/RECORD"))
        record = z.read(record_path).decode("utf-8")
    marker = f".data/scripts/av{_EXE_SUFFIX},"
    av_lines = [line for line in record.splitlines() if marker in line]
    assert av_lines, "RECORD has no entry for the injected av binary"
    line = av_lines[0]
    fields = line.split(",")
    assert len(fields) == 3
    assert fields[1].startswith("sha256=")
    assert int(fields[2]) > 50_000


@pytest.fixture(scope="module")
def built_meta_wheel(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("meta-wheel-test")
    result = subprocess.run(  # isolation: ok - wheel build, no repo or network
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(out_dir), str(REPO_ROOT / "packaging" / "aether-vault")],
        cwd=str(REPO_ROOT), capture_output=True, timeout=300, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (wheel,) = out_dir.glob("*.whl")
    return wheel


def test_the_two_distributions_split_cleanly(built_wheel, built_meta_wheel):
    """`aether-vault-lite` carries the code and no server dependency; `aether-vault` is only the `av_main` marker."""
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import check_dists

    lite_name, lite_version, lite_requires, lite_files = check_dists.read_wheel(built_wheel[0])
    meta_name, meta_version, meta_requires, meta_files = check_dists.read_wheel(built_meta_wheel)
    assert (lite_name, meta_name) == ("aether-vault-lite", "aether-vault") and lite_version == meta_version
    assert f"aether-vault-lite=={meta_version}" in [r.replace(" ", "") for r in meta_requires]
    assert meta_files == ["av_main/__init__.py"]
    assert not set(lite_files) & set(meta_files)
    assert not {check_dists._name(r) for r in lite_requires} & {check_dists._name(r) for r in check_dists.MAIN_DEPS}
    assert "av_cli/main.py" in lite_files and "av_server/server.py" in lite_files


def _run(command: list, cwd: Path, env: dict, timeout: int = 900, ok: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(command, cwd=str(cwd), env=env, capture_output=True, timeout=timeout,  # isolation: ok - temp folders
                          encoding="utf-8", errors="replace")
    assert not ok or done.returncode == 0, f"{command}\n{done.stdout}\n{done.stderr}"
    return done


def _environment(where: Path, env: dict) -> str:
    """The Python of a new environment that finds this one's packages but not its editable installs: a plain path
    line adds the folder without running the .pth files in it."""
    import click

    _run([sys.executable, "-m", "venv", "--without-pip", str(where)], where.parent, env)
    python = str(where / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
    site = _run([python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], where.parent, env).stdout.strip()
    Path(site, "deps.pth").write_text(str(Path(click.__file__).resolve().parents[1]) + "\n", encoding="utf-8")
    return python


@pytest.fixture(scope="module")
def trial(tmp_path_factory):
    """A copy of the project with one more area, made by the scaffold and only for AV Main. Nothing outside that
    folder is edited by hand: the registry is generated."""
    root = tmp_path_factory.mktemp("trial-area") / "project"
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", "build", "*.egg-info", "node_modules", "_areas", "target", "dist")
    for name in ("python", "src", "packaging", "scripts"):
        shutil.copytree(REPO_ROOT / name, root / name, ignore=skip)
    for name in ("setup.py", "pyproject.toml", "MANIFEST.in", "README.md", "LICENSE"):
        shutil.copy2(REPO_ROOT / name, root / name)
    home = root.parent / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "AV_CLIENT_EDITION")}
    env.update(HOME=str(home), USERPROFILE=str(home), AV_NO_DAEMON="1", SETUPTOOLS_SCM_PRETEND_VERSION="1.17.0",
               PYTHONDONTWRITEBYTECODE="1", AV_TEST_LIVE_REGISTRY="", PYTHONIOENCODING="utf-8")
    _run([sys.executable, str(root / "scripts" / "new_area.py"), "trialarea", "--root", str(root)], root, env)
    _run([sys.executable, str(root / "scripts" / "build_registry.py"), "--root", str(root)], root,
         {**env, "PYTHONPATH": str(root / "python")})
    return root, env


_AV = "from av_cli.launcher import main; main()"  # what `av-py` runs


def _av(python: str, cwd: Path, env: dict, *args: str) -> tuple[int, str]:
    done = _run([python, "-c", _AV, *args], cwd, env, timeout=120, ok=False)
    return done.returncode, done.stdout + done.stderr


def test_a_scaffolded_area_works_on_every_surface_from_source(trial, tmp_path):
    root, env = trial
    env = {**env, "PYTHONPATH": str(root / "python")}
    code, out = _av(sys.executable, tmp_path, {**env, "AV_CLIENT_EDITION": "main"}, "--output", "json", "trialarea", "show")
    assert code == 0 and json.loads(out)["data"] == {"area": "trialarea"}, out
    code, out = _av(sys.executable, tmp_path, {**env, "AV_CLIENT_EDITION": "lite"}, "trialarea", "show")
    assert code == 27, out
    assert _av(sys.executable, tmp_path, {**env, "AV_CLIENT_EDITION": "main"}, "init", "--mode", "local", "--yes",
               "--no-repl")[0] == 0
    sdk = "from av_sdk import Repo\nprint(Repo('.').trialarea_show())"
    assert "trialarea" in _run([sys.executable, "-c", sdk], tmp_path, {**env, "AV_CLIENT_EDITION": "main"}).stdout
    refused = _run([sys.executable, "-c", sdk], tmp_path, {**env, "AV_CLIENT_EDITION": "lite"}, ok=False)
    assert refused.returncode != 0 and "requires AV Main" in refused.stderr
    server = ("from fastapi.testclient import TestClient\nfrom av_server.app import app\n"
              "print(TestClient(app).get('/api/trialarea').json())")
    assert "{'area': 'trialarea'}" in _run([sys.executable, "-c", server], tmp_path, env).stdout


def test_a_main_only_area_ships_in_the_main_wheel_alone(trial, tmp_path, monkeypatch):
    root, env = trial
    dist = tmp_path / "dist"
    # a build copies the native launcher into its interpreter's scripts folder, so it gets one of its own
    builder = _environment(tmp_path / "builder", env)
    _run([builder, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(dist)], root, env)
    # by way of the sdist, as a release builds it: there is no source tree behind it then
    _run([builder, "-m", "build", "--no-isolation", "--outdir", str(dist), str(root / "packaging" / "aether-vault")],
         root, env)
    (lite,) = dist.glob("aether_vault_lite-*.whl")
    (main,) = dist.glob("aether_vault-*.whl")
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import check_dists

    monkeypatch.setattr(check_dists, "ROOT", root)
    lite_files, main_files = check_dists.read_wheel(lite)[3], check_dists.read_wheel(main)[3]
    assert not [n for n in lite_files if n.startswith("av_areas/trialarea/")]
    assert {"av_areas/trialarea/area.py", "av_areas/trialarea/command.py", "av_areas/trialarea/server/routes.py",
            "av_main/__init__.py"} <= set(main_files)
    assert not set(lite_files) & set(main_files)

    # a clean environment: the installed packages come from the wheels, their dependencies from this one
    python = _environment(tmp_path / "clean", env)

    def pip(*args: str) -> None:
        _run([sys.executable, "-m", "pip", "--python", python, *args], tmp_path, env)

    def show() -> tuple[int, str]:
        return _av(python, tmp_path, env, "trialarea", "show")

    pip("install", "--no-deps", "--no-index", str(lite))
    code, out = show()
    assert code == 27 and "requires AV Main" in out, out
    assert "trialarea" not in _av(python, tmp_path, env, "--help")[1]
    pip("install", "--no-deps", "--no-index", str(main))  # AV Main over AV Lite
    assert show() == (0, "trialarea\n")
    pip("uninstall", "--yes", "aether-vault")             # and removed again
    assert show()[0] == 27
    assert _av(python, tmp_path, env, "--version")[0] == 0

