"""scripts/check_dists.py on fabricated artifacts: every way the two distributions can disagree is reported."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_dists  # noqa: E402


def wheel(directory: Path, name: str, version: str, requires: list[str], files: dict[str, str]) -> None:
    info = f"{name.replace('-', '_')}-{version}.dist-info"
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(f"Requires-Dist: {r}\n" for r in requires)
    with zipfile.ZipFile(directory / f"{name.replace('-', '_')}-{version}-py3-none-any.whl", "w") as archive:
        archive.writestr(f"{info}/METADATA", meta)
        for path, content in files.items():
            archive.writestr(path, content)


def sdists(directory: Path, version: str = "1.0.0") -> None:
    for prefix in ("aether_vault_lite", "aether_vault"):
        (directory / f"{prefix}-{version}.tar.gz").write_bytes(b"x")


def good(directory: Path) -> None:
    wheel(directory, "aether-vault-lite", "1.0.0", ["click", "aether-vault-plugin-sdk<2,>=1.0", "boto3; extra == 's3'"], {"av_cli/main.py": ""})
    wheel(directory, "aether-vault", "1.0.0", ["aether-vault-lite==1.0.0", "aether-vault-driver>=1,<2", "fastapi"], {"av_main/__init__.py": ""})
    sdists(directory)


def test_a_consistent_pair_passes(tmp_path, capsys):
    good(tmp_path)
    assert check_dists.main([str(tmp_path)]) == 0
    assert "consistent" in capsys.readouterr().out


def test_usage_and_missing_artifacts(tmp_path, capsys):
    assert check_dists.main([]) == 2
    assert check_dists.main([str(tmp_path)]) == 1
    errors = capsys.readouterr().err
    assert "no aether-vault-lite wheel" in errors and "expected exactly one aether-vault wheel" in errors and "no sdist" in errors


def test_every_inconsistency_is_reported(tmp_path):
    wheel(tmp_path, "aether-vault-lite", "2.0.0", ["fastapi>=1"], {"av_main/__init__.py": "", "av_cli/x.py": ""})
    wheel(tmp_path, "aether-vault", "1.0.0", ["aether-vault-lite==0.9"], {"av_main/__init__.py": "", "av_cli/x.py": ""})
    sdists(tmp_path)
    found = " | ".join(check_dists.problems(tmp_path))
    for needle in ("versions differ", "does not require aether-vault-lite==1.0.0", "installs more than av_main",
                   "requires AV Main packages", "both distributions install"):
        assert needle in found, needle


def driver_wheel(directory: Path, requires=None, files=None, version="1.0.0") -> None:
    wheel(directory, "aether-vault-driver", version, ["aether-vault-lite>=1.16,<2"] if requires is None else requires,
          {"av_driver/__init__.py": "", "av_driver_core.cp313-win_amd64.pyd": ""} if files is None else files)


def test_a_driver_wheel_with_its_own_version_passes(tmp_path):
    good(tmp_path)
    driver_wheel(tmp_path)
    (tmp_path / "aether_vault_driver-1.0.0.tar.gz").write_bytes(b"x")
    assert check_dists.problems(tmp_path) == []


def test_every_way_the_driver_can_disagree_is_reported(tmp_path):
    wheel(tmp_path, "aether-vault-lite", "1.0.0", ["aether-vault-driver>=1,<2"], {"av_cli/x.py": ""})
    wheel(tmp_path, "aether-vault", "1.0.0", ["aether-vault-lite==1.0.0"], {"av_main/__init__.py": ""})
    driver_wheel(tmp_path, requires=["aether-vault>=1"], files={"av_driver/a.py": "", "av_cli/x.py": "", "av_main/__init__.py": ""})
    sdists(tmp_path)
    found = " | ".join(check_dists.problems(tmp_path))
    for needle in ("aether-vault does not require aether-vault-driver>=1,<2", "lite requires the driver", "does not require aether-vault-lite>=1.16,<2",
                   "requires AV Main; it must depend on AV Lite only", "installs more than av_driver", "shares files", "no sdist starting with aether_vault_driver-"):
        assert needle in found, needle


def test_driver_wheels_of_two_versions_are_refused(tmp_path):
    good(tmp_path)
    driver_wheel(tmp_path)
    driver_wheel(tmp_path, version="1.0.1")
    (tmp_path / "aether_vault_driver-1.0.0.tar.gz").write_bytes(b"x")
    assert "wheels of different versions" in " | ".join(check_dists.problems(tmp_path))


def test_version_bounds_in_the_order_a_built_wheel_writes_them(tmp_path):
    good(tmp_path)
    wheel(tmp_path, "aether-vault", "1.0.0", ["aether-vault-lite==1.0.0", "aether-vault-driver<2,>=1", "fastapi"], {"av_main/__init__.py": ""})
    assert check_dists.problems(tmp_path) == []
    wheel(tmp_path, "aether-vault-lite", "1.0.0", ["aether-vault-driver<2,>=1"], {"av_cli/x.py": ""})
    assert any("lite requires the driver" in p for p in check_dists.problems(tmp_path))


def test_the_plugin_sdk_stays_small_and_required(tmp_path, capsys):
    good(tmp_path)
    wheel(tmp_path, "aether-vault-plugin-sdk", "1.0.0", [], {"av_plugin_sdk/base.py": ""})
    assert check_dists.main([str(tmp_path)]) == 0, capsys.readouterr().err
    wheel(tmp_path, "aether-vault-plugin-sdk", "1.0.0", ["requests"], {"av_plugin_sdk/base.py": "", "av_cli/x.py": ""})
    wheel(tmp_path, "aether-vault-lite", "1.0.0", ["click"], {"av_cli/main.py": ""})
    found = "\n".join(check_dists.problems(tmp_path))
    for needle in ("does not require aether-vault-plugin-sdk>=1.0,<2", "has requirements", "installs more than av_plugin_sdk"):
        assert needle in found


def test_main_only_area_folders_belong_to_the_main_wheel(tmp_path, monkeypatch):
    registry = tmp_path / "python" / "av_areas" / "registry.py"
    registry.parent.mkdir(parents=True)
    registry.write_text("MAIN_ONLY = (\n    'av_areas.fleet',\n)\n", encoding="utf-8")
    monkeypatch.setattr(check_dists, "ROOT", tmp_path)
    assert check_dists.main_only_folders() == ("av_areas/fleet/",)
    requires = ["aether-vault-lite==1.0.0", "aether-vault-driver>=1,<2"]
    lite = ["click", "aether-vault-plugin-sdk<2,>=1.0"]
    wheel(tmp_path, "aether-vault-lite", "1.0.0", lite, {"av_cli/main.py": "", "av_areas/fleet/area.py": ""})
    wheel(tmp_path, "aether-vault", "1.0.0", requires, {"av_main/__init__.py": ""})
    sdists(tmp_path)
    found = " | ".join(check_dists.problems(tmp_path))
    assert "lacks the areas only it carries" in found and "carries folders of AV Main" in found
    wheel(tmp_path, "aether-vault-lite", "1.0.0", lite, {"av_cli/main.py": ""})
    wheel(tmp_path, "aether-vault", "1.0.0", requires, {"av_main/__init__.py": "", "av_areas/fleet/area.py": ""})
    assert check_dists.problems(tmp_path) == []
    registry.write_text("AREAS = {}\n", encoding="utf-8")
    assert check_dists.main_only_folders() == ()
