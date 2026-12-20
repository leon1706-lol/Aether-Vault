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
    wheel(directory, "aether-vault-lite", "1.0.0", ["click", "boto3; extra == 's3'"], {"av_cli/main.py": ""})
    wheel(directory, "aether-vault", "1.0.0", ["aether-vault-lite==1.0.0", "fastapi"], {"av_main/__init__.py": ""})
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
