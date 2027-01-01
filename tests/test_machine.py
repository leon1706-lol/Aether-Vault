"""`av migrate` / `av hardware` / performance profiles (V1.8.0). The export/import tests use a
real throwaway git repo and a fake home; hardware probes are injected, so nothing needs a GPU."""
import json
import re
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_engine import perfprofile
from av_engine import machine
from av_cli import core
from av_engine.fsutil import long_path
from av_cli.main import cli

NEW_NOW = "2026-12-07"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path):
    """A committed git repo with ignored state, an untracked file, a secret, and a fake home."""
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".gitignore").write_text(".av/\n.env\nvenv/\nbuild/\n", encoding="utf-8")
    (root / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    (root / ".av").mkdir()
    (root / ".av" / "HEAD").write_text("ref: main\n", encoding="utf-8")
    (root / ".av" / "keys").mkdir()
    (root / ".av" / "keys" / "ed25519.key").write_text("PRIVATE", encoding="utf-8")
    (root / "notes").mkdir()
    (root / "notes" / "local.txt").write_text("untracked\n", encoding="utf-8")
    (root / ".env").write_text("AV_API_TOKEN=abc\n", encoding="utf-8")
    (root / "venv").mkdir()
    (root / "venv" / "junk.py").write_text("x", encoding="utf-8")
    (root / "build").mkdir()
    (root / "build" / "o.obj").write_text("x", encoding="utf-8")

    home = tmp_path / "home"
    key = machine.claude_project_key(root)
    memory = home / ".claude" / "projects" / key / "memory"
    long_path(memory).mkdir(parents=True)
    long_path(memory / "MEMORY.md").write_text(f"root is {root} and also {str(root).replace(chr(92), '/')}\n", encoding="utf-8")
    (home / ".claude" / "plans").mkdir()
    (home / ".claude" / "plans" / "plan.md").write_text(f"see {root}\n", encoding="utf-8")
    (home / ".aether-vault").mkdir()
    (home / ".aether-vault" / "config.json").write_text('{"profile": "workstation"}', encoding="utf-8")
    (home / ".aether-vault" / "session.json").write_text('{"token": "s"}', encoding="utf-8")
    (home / ".aether-vault" / "run").mkdir()
    (home / ".aether-vault" / "run" / "daemon.sock").write_text("x", encoding="utf-8")
    return root, home, tmp_path


def _export(root, home, dest, **kw):
    return machine.export_transfer(root, dest, home=home, fs_type=lambda p: "NTFS", **kw)


# --- filters ------------------------------------------------------------------

def test_claude_project_key_replaces_every_odd_character():
    assert machine.claude_project_key(Path("C:/a b/c_d")).endswith("-a-b-c-d")


@pytest.mark.parametrize("path,secret", [
    (".env", True), (".env.local", True), (".env.example", False), ("deploy/server.key", True),
    (".av/keys/ed25519.pub", True), ("src/keys.py", False), ("session.json", True), ("docs/a.pem.sample", False)])
def test_is_secret(path, secret):
    assert machine.is_secret(path) is secret


@pytest.mark.parametrize("path,excluded", [
    ("venv/Lib/x.py", True), ("webui/node_modules/a/b.js", True), ("a/__pycache__/x.pyc", True),
    ("build/lib/x", True), ("python/aether_core.cp314-win_amd64.pyd", True), ("python/av_core/_version.py", True),
    ("python/aether_vault.egg-info/PKG-INFO", True), ("aether-vault-server.tar", True),
    ("webui/tsconfig.tsbuildinfo", True), (".av/HEAD", False), ("Aether-vault-Obsidian-Vault/a.md", False)])
def test_is_excluded(path, excluded):
    assert machine.is_excluded(path) is excluded


def test_remap_text_rewrites_both_slash_styles():
    out = machine.remap_text("C:\\old\\p and C:/old/p", {"C:\\old\\p": "D:\\new"})
    assert out == "D:\\new and D:/new"


def test_remap_text_is_one_pass_and_respects_name_boundaries():
    # The new path contains the old one: it must not be rewritten a second time.
    assert machine.remap_text("C:\\p\\a and C:/p/a", {"C:\\p": "C:\\p2"}) == "C:\\p2\\a and C:/p2/a"
    # A longer sibling name is left alone.
    assert machine.remap_text("C:\\p-other C:\\p_x C:\\p", {"C:\\p": "D:\\q"}) == "C:\\p-other C:\\p_x D:\\q"


# --- export / import / verify ---------------------------------------------------

def test_export_plans_state_not_caches_and_withholds_secrets(project):
    root, home, tmp = project
    result = _export(root, home, tmp / "usb", dry_run=True)
    assert result["dry_run"] and result["bundle"] is None
    assert {"repo:notes", "repo:.av", "claude:projects", "claude:plans", "av_home:config.json"} <= set(result["by_folder"])
    assert not any(k.startswith(("repo:venv", "repo:build")) for k in result["by_folder"])
    assert ".env" in result["secrets_skipped"] and ".av/keys/ed25519.key" in result["secrets_skipped"]
    assert "~/.aether-vault/session.json" in result["secrets_skipped"]
    assert not (tmp / "usb").exists()  # a dry run writes nothing


def test_export_refuses_a_dirty_tree_unless_allowed(project):
    root, home, tmp = project
    (root / "tracked.txt").write_text("changed\n", encoding="utf-8")
    with pytest.raises(machine.TransferError, match="uncommitted"):
        _export(root, home, tmp / "usb")
    result = _export(root, home, tmp / "usb", allow_dirty=True, dry_run=True)
    assert "repo:tracked.txt" in result["by_folder"]


def test_include_secrets_copies_them(project):
    root, home, tmp = project
    result = _export(root, home, tmp / "usb", include_secrets=True)
    assert result["secrets_skipped"] == []
    assert (tmp / "usb" / "av-transfer" / "repo" / ".env").is_file()
    assert (tmp / "usb" / "av-transfer" / "av_home" / "session.json").is_file()


def test_round_trip_places_state_and_remaps_claude_memory(project):
    root, home, tmp = project
    result = _export(root, home, tmp / "usb")
    transfer = tmp / "usb" / "av-transfer"
    assert (transfer / "repo.bundle").is_file() and Path(result["manifest"]).is_file()
    manifest = json.loads((transfer / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["tool"] == "aether-vault" and all(len(f["sha256"]) == 64 for f in manifest["files"])
    assert not (transfer / "av_home" / "run").exists()

    new_root, new_home = tmp / "proj2", tmp / "home2"
    new_root.mkdir()
    out = machine.import_transfer(tmp / "usb", new_root, home=new_home)
    assert out["written"] > 0 and Path(out["report"]).is_file()
    assert (new_root / "notes" / "local.txt").read_text(encoding="utf-8") == "untracked\n"
    assert not (new_root / ".env").exists()
    assert (new_home / ".aether-vault" / "config.json").is_file()

    old_key, new_key = machine.claude_project_key(root), machine.claude_project_key(new_root)
    old_md = long_path(new_home / ".claude" / "projects" / old_key / "memory" / "MEMORY.md").read_text(encoding="utf-8")
    new_md = long_path(new_home / ".claude" / "projects" / new_key / "memory" / "MEMORY.md").read_text(encoding="utf-8")
    assert str(root) in old_md  # the old key's folder is kept exactly as it was
    assert str(new_root.resolve()) in new_md
    assert re.search(re.escape(str(root)) + r"(?![\w-])", new_md) is None  # the old root is gone (proj2 contains proj)
    assert str(new_root.resolve()) in (new_home / ".claude" / "plans" / "plan.md").read_text(encoding="utf-8")

    check = machine.verify_transfer(transfer / "manifest.json", new_root, home=new_home)
    assert check["ok"] and set(check["by_area"]) == {"repo", "av_home", "claude"}


def test_bundle_clones_with_the_same_head(project):
    root, home, tmp = project
    _export(root, home, tmp / "usb")
    subprocess.run(["git", "clone", "-q", str(tmp / "usb" / "av-transfer" / "repo.bundle"), str(tmp / "clone")], check=True, capture_output=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp / "clone", capture_output=True, text=True, check=True).stdout.strip()
    manifest = json.loads((tmp / "usb" / "av-transfer" / "manifest.json").read_text(encoding="utf-8"))
    assert head == manifest["git_head"]


def test_corrupt_copy_blocks_the_whole_import(project):
    root, home, tmp = project
    _export(root, home, tmp / "usb")
    (tmp / "usb" / "av-transfer" / "repo" / "notes" / "local.txt").write_text("tampered", encoding="utf-8")
    new_root = tmp / "proj2"
    new_root.mkdir()
    with pytest.raises(machine.TransferError, match="corrupt: repo/notes/local.txt"):
        machine.import_transfer(tmp / "usb", new_root, home=tmp / "home2")
    assert not (new_root / ".av").exists() and not (tmp / "home2").exists()


def test_import_conflicts_need_yes(project):
    root, home, tmp = project
    _export(root, home, tmp / "usb")
    new_root = tmp / "proj2"
    (new_root / "notes").mkdir(parents=True)
    (new_root / "notes" / "local.txt").write_text("different", encoding="utf-8")
    with pytest.raises(machine.TransferError, match="--yes"):
        machine.import_transfer(tmp / "usb", new_root, home=tmp / "home2")
    dry = machine.import_transfer(tmp / "usb", new_root, home=tmp / "home2", dry_run=True)
    assert len(dry["conflicts"]) == 1 and dry["written"] == 0
    machine.import_transfer(tmp / "usb", new_root, home=tmp / "home2", yes=True)
    assert (new_root / "notes" / "local.txt").read_text(encoding="utf-8") == "untracked\n"


def test_second_import_is_a_no_op(project):
    root, home, tmp = project
    _export(root, home, tmp / "usb")
    new_root = tmp / "proj2"
    new_root.mkdir()
    first = machine.import_transfer(tmp / "usb", new_root, home=tmp / "home2")
    second = machine.import_transfer(tmp / "usb", new_root, home=tmp / "home2")
    assert second["written"] == 0 and second["skipped"] == first["written"] + first["skipped"]


def test_verify_covers_user_state_and_claude_memory(project):
    root, home, tmp = project
    _export(root, home, tmp / "usb")
    new_root, new_home = tmp / "proj2", tmp / "home2"
    new_root.mkdir()
    machine.import_transfer(tmp / "usb", new_root, home=new_home)
    manifest = tmp / "usb" / "av-transfer" / "manifest.json"
    (new_home / ".aether-vault" / "config.json").write_text("{}", encoding="utf-8")
    (new_home / ".claude" / "plans" / "plan.md").unlink()
    bad = machine.verify_transfer(manifest, new_root, home=new_home)
    assert not bad["ok"]
    assert any(p.endswith("config.json") for p in bad["different"]) and any(p.endswith("plan.md") for p in bad["missing"])


def test_export_resumes_and_repairs_a_missing_copy(project):
    root, home, tmp = project
    _export(root, home, tmp / "usb")
    copy = tmp / "usb" / "av-transfer" / "repo" / "notes" / "local.txt"
    copy.unlink()
    _export(root, home, tmp / "usb")
    assert copy.read_text(encoding="utf-8") == "untracked\n"


def test_fat32_refuses_a_file_over_four_gib(project, monkeypatch):
    root, home, tmp = project
    monkeypatch.setattr(machine, "FAT32_MAX_FILE", 5)  # stands in for 4 GiB
    with pytest.raises(machine.TransferError, match="FAT32.*4 GiB"):
        machine.export_transfer(root, tmp / "usb", home=home, fs_type=lambda p: "FAT32", dry_run=True)
    ok = machine.export_transfer(root, tmp / "usb", home=home, fs_type=lambda p: "exFAT", dry_run=True)
    assert ok["filesystem"] == "exFAT"


def test_not_enough_free_space_is_refused(project):
    root, home, tmp = project

    class Usage:
        free = 10

    with pytest.raises(machine.TransferError, match="GB free"):
        machine.export_transfer(root, tmp / "usb", home=home, fs_type=lambda p: "NTFS", disk_usage=lambda p: Usage)


# --- hardware -------------------------------------------------------------------

def _hw(ram, gpu=True, cuda=True, driver="600.10", arch=("sm_120",), docker_gb=None, active="default"):
    return {"ram_gb": ram, "profile_active": active,
            "gpu": {"name": "RTX 5080", "driver": driver, "capability": "12.0", "vram_gb": 16.0} if gpu else None,
            "torch": {"installed": True, "cuda_build": "13.2" if cuda else None, "cuda_available": cuda, "arch_list": list(arch)},
            "docker": {"present": docker_gb is not None, "running": True, "memory_gb": docker_gb}}


@pytest.mark.parametrize("hw,cls", [
    (_hw(32), "workstation"), (_hw(32, cuda=False), "default"), (_hw(16), "default"),
    (_hw(3.9, gpu=False, cuda=False), "lowmem"), (_hw(None, gpu=False, cuda=False), "default")])
def test_hardware_class(hw, cls):
    assert machine.hardware_class(hw) == cls


def test_hints_flag_each_gap():
    hints = " | ".join(machine.hardware_hints(_hw(32, driver="570.1", arch=("sm_90",), docker_gb=4)))
    assert "sm_120" in hints and "R595" in hints and "wsl2" in hints and "--set workstation" in hints
    assert "CPU build" in " ".join(machine.hardware_hints(_hw(32, cuda=False)))
    assert "no NVIDIA GPU" in " ".join(machine.hardware_hints(_hw(8, gpu=False, cuda=False)))
    assert not any("profile" in h for h in machine.hardware_hints(_hw(32, active="workstation", driver="600.1")))


def test_detect_hardware_uses_injected_probes():
    probes = {"cpu": lambda: {"name": "Zen 5", "logical": 32, "physical": 16}, "ram_gb": lambda: 32.0,
              "gpu": lambda: None, "torch": lambda: {"installed": False}, "docker": lambda: {"present": False},
              "wslconfig": lambda: None, "sha": lambda: {"available": True, "active": "sha-ni"}}
    hw = machine.detect_hardware(probes)
    assert hw["cpu"]["logical"] == 32 and hw["sha"]["active"] == "sha-ni"
    assert "sha-256: sha-ni" in machine.render_hardware(hw)


def test_gpu_facts_parses_nvidia_smi():
    run = lambda cmd, **kw: (0, "NVIDIA GeForce RTX 5080, 16303 MiB, 596.21, 12.0\n")
    gpu = machine.gpu_facts(run)
    assert gpu["name"].endswith("RTX 5080") and gpu["capability"] == "12.0" and gpu["vram_gb"] == 17.1
    assert machine.gpu_facts(lambda cmd, **kw: (127, "")) is None


def test_cpu_facts_reads_cim_on_windows():
    run = lambda cmd, **kw: (0, "AMD Ryzen 9 9950X3D 16-Core Processor|16\n")
    cpu = machine.cpu_facts(run, windows=True)
    assert cpu["name"].startswith("AMD Ryzen 9") and cpu["physical"] == 16


def test_sha_backends_agree_on_this_machine():
    check = machine.verify_sha_backends(1)
    assert check["status"] in ("ok", "skip") and check["status"] != "fail"


def test_verify_hardware_cpu_only_never_touches_cuda():
    checks = machine.verify_hardware(cpu_only=True, quick=True)
    assert {c["name"] for c in checks} >= {"sha-256 backends", "cuda"}
    assert next(c for c in checks if c["name"] == "cuda")["status"] == "skip"
    assert not [c for c in checks if c["status"] == "fail"]


# --- performance profiles -------------------------------------------------------

@pytest.fixture
def profile_env(tmp_path, monkeypatch):
    monkeypatch.setattr(perfprofile, "_config_path", lambda: tmp_path / "config.json")
    for var in ("AV_PROFILE", "AV_THREADS", "AV_NATIVE_THREADS_MAX", "AV_STAGE_WORKERS_MAX", "AV_STAGE_BUFFER_MB"):
        monkeypatch.delenv(var, raising=False)
    perfprofile.reset_cache()
    yield tmp_path
    perfprofile.reset_cache()


def test_default_profile_changes_nothing(profile_env):
    assert perfprofile.active_profile_name() == "default"
    assert core.native_threads_cap() == 16
    assert core._stage_buffer_cap_bytes() == 32 << 20
    assert core.resolve_threads(None) == 0
    assert core.python_pool_size(64) == 8


def test_workstation_profile_raises_the_caps(profile_env, monkeypatch):
    monkeypatch.setenv("AV_PROFILE", "workstation")
    perfprofile.reset_cache()
    assert core.native_threads_cap() == 32
    assert core._stage_buffer_cap_bytes() == 128 << 20
    assert core.python_pool_size(64) == 16
    assert core.effective_stage_workers(0, available_mb=100_000) <= 16


def test_lowmem_profile_lowers_them(profile_env, monkeypatch):
    monkeypatch.setenv("AV_PROFILE", "lowmem")
    perfprofile.reset_cache()
    assert core.resolve_threads(None) == 2
    assert core.native_threads_cap() == 4
    assert core.effective_stage_workers(0, available_mb=100_000) == 2


def test_env_and_flags_beat_the_profile(profile_env, monkeypatch):
    monkeypatch.setenv("AV_PROFILE", "workstation")
    perfprofile.reset_cache()
    monkeypatch.setenv("AV_NATIVE_THREADS_MAX", "6")
    monkeypatch.setenv("AV_STAGE_BUFFER_MB", "16")
    monkeypatch.setenv("AV_STAGE_WORKERS_MAX", "3")
    monkeypatch.setenv("AV_THREADS", "5")
    assert core.native_threads_cap() == 6 and core._stage_buffer_cap_bytes() == 16 << 20
    assert core.effective_stage_workers(8, available_mb=100_000) == 3
    assert core.resolve_threads(None) == 5 and core.resolve_threads(None, cli_threads=7) == 7


def test_native_cap_never_exceeds_the_cpp_ceiling(profile_env, monkeypatch):
    monkeypatch.setenv("AV_NATIVE_THREADS_MAX", "500")
    assert core.native_threads_cap() == 64


def test_profile_comes_from_user_config_and_ignores_typos(profile_env, monkeypatch):
    (profile_env / "config.json").write_text('{"profile": "workstation", "x": 1}', encoding="utf-8")
    perfprofile.reset_cache()
    assert perfprofile.active_profile_name() == "workstation"
    monkeypatch.setenv("AV_PROFILE", "turbo")  # unknown: ignored, config still wins
    perfprofile.reset_cache()
    assert perfprofile.active_profile_name() == "workstation"
    (profile_env / "config.json").write_text('{"profile": "nope"}', encoding="utf-8")
    monkeypatch.delenv("AV_PROFILE")
    perfprofile.reset_cache()
    assert perfprofile.active_profile_name() == "default"


def test_set_profile_keeps_other_keys(profile_env):
    (profile_env / "config.json").write_text('{"auto_update": false}', encoding="utf-8")
    perfprofile.set_profile("workstation")
    assert json.loads((profile_env / "config.json").read_text(encoding="utf-8")) == {"auto_update": False, "profile": "workstation"}
    with pytest.raises(ValueError):
        perfprofile.set_profile("turbo")


# --- CLI ----------------------------------------------------------------------

def test_cli_hardware_profile_set_and_show(profile_env):
    runner = CliRunner()
    shown = json.loads(runner.invoke(cli, ["--output", "json", "hardware", "profile"]).output)
    assert shown["ok"] and shown["data"]["active"] == "default"
    set_ = json.loads(runner.invoke(cli, ["--output", "json", "hardware", "profile", "--set", "workstation"]).output)
    assert set_["data"]["active"] == "workstation" and set_["data"]["set"] is True
    text = runner.invoke(cli, ["hardware", "profile"]).output
    assert "profile: workstation" in text and "native_threads_max" in text


def test_cli_hardware_show_json_envelope(monkeypatch):
    monkeypatch.setattr(machine, "detect_hardware", lambda probes=None: {
        **_hw(32), "os": "x", "python": "3", "cpu": {"name": "c", "physical": 16, "logical": 32}, "sha": {"available": False}})
    env = json.loads(CliRunner().invoke(cli, ["--output", "json", "hardware", "show"]).output)
    assert env["ok"] and env["data"]["class"] == "workstation" and env["meta"]["command"] == "hardware show"


def test_cli_verify_fails_with_validation_when_a_check_fails(monkeypatch):
    monkeypatch.setattr(machine, "verify_hardware", lambda **kw: [{"name": "cuda", "status": "fail", "detail": "no device"}])
    result = CliRunner().invoke(cli, ["--output", "json", "hardware", "verify"])
    env = json.loads(result.output)
    assert result.exit_code == 15 and env["error"]["code"] == "validation" and env["error"]["data"]["checks"][0]["name"] == "cuda"


def test_cli_migrate_needs_its_required_flags():
    for args in (["migrate", "export"], ["migrate", "import"], ["migrate", "verify"]):
        assert CliRunner().invoke(cli, args).exit_code == 2


def test_cli_migrate_round_trip_json(project, monkeypatch):
    root, home, tmp = project
    monkeypatch.chdir(root)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(machine, "filesystem_type", lambda p: "NTFS")
    runner = CliRunner()
    out = json.loads(runner.invoke(cli, ["--output", "json", "migrate", "export", "--dest", str(tmp / "usb")]).output)
    assert out["ok"] and out["data"]["files"] > 0 and out["data"]["filesystem"] == "NTFS"
    new_root = tmp / "proj2"
    new_root.mkdir()
    monkeypatch.chdir(new_root)
    args = ["--output", "json", "migrate", "import", "--source", str(tmp / "usb"), "--home", str(tmp / "home2")]
    assert json.loads(runner.invoke(cli, args).output)["data"]["written"] > 0
    v = runner.invoke(cli, ["--output", "json", "migrate", "verify", "--manifest",
                            str(tmp / "usb" / "av-transfer" / "manifest.json"), "--home", str(tmp / "home2")])
    assert json.loads(v.output)["data"]["ok"] is True
    (new_root / "notes" / "local.txt").write_text("x", encoding="utf-8")
    bad = runner.invoke(cli, ["--output", "json", "migrate", "verify", "--manifest",
                              str(tmp / "usb" / "av-transfer" / "manifest.json"), "--home", str(tmp / "home2")])
    assert bad.exit_code == 15 and json.loads(bad.output)["error"]["code"] == "validation"


def test_native_pool_honours_an_explicit_request_up_to_its_ceiling():
    """V1.8.0: the C++ pool no longer clamps an explicit request to 16; 64 is the ceiling."""
    ext = core._get_aether_core()
    if ext is None or not hasattr(ext, "get_max_threads"):
        pytest.skip("native core not built")
    try:
        ext.set_max_threads(32)
        assert ext.get_max_threads() == 32
        ext.set_max_threads(500)
        assert ext.get_max_threads() == 64
    finally:
        ext.set_max_threads(0)


def test_long_path_passes_max_path_on_windows(tmp_path):
    deep = tmp_path.joinpath(*["d" * 40] * 8)
    assert len(str(deep)) > 300
    long_path(deep).mkdir(parents=True)
    long_path(deep / "f.txt").write_text("x", encoding="utf-8")
    assert long_path(deep / "f.txt").read_text(encoding="utf-8") == "x"
    assert machine.sha256_copy(deep / "f.txt", None) == machine.sha256_copy(long_path(deep / "f.txt"), None)
    assert long_path(long_path(deep)) == long_path(deep)
    assert machine._walk(tmp_path.joinpath(*["d" * 40] * 2)) == ["/".join(["d" * 40] * 6 + ["f.txt"])]


def test_long_path_is_identity_off_windows(monkeypatch):
    import types

    from av_engine import fsutil

    # Patching the real os.name breaks pathlib on Python 3.10; swap only fsutil's reference.
    monkeypatch.setattr(fsutil, "os", types.SimpleNamespace(name="posix"))
    assert long_path("a/b/c") == Path("a/b/c")


def test_claude_keys_found_when_the_key_folder_itself_is_past_max_path(tmp_path):
    root = tmp_path.joinpath(*["p" * 20] * 3)
    key = machine.claude_project_key(root)
    claude = tmp_path.joinpath(*["h" * 40] * 3) / ".claude"
    long_path(claude / "projects" / key / "memory").mkdir(parents=True)
    assert len(str(claude / "projects" / key)) > 260
    assert machine.claude_keys_for(claude, key) == [key]
