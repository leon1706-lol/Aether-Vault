"""scripts/backfill_attestations.py with a fake `gh`."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import backfill_attestations as ba  # noqa: E402


def _done(out="", code=0, err=""):
    return subprocess.CompletedProcess([], code, out, err)


class FakeGh:
    def __init__(self, releases, attested=True, verify_ok=True):
        self.releases, self.attested, self.verify_ok, self.calls = releases, attested, verify_ok, []

    def __call__(self, cmd, cwd):
        self.calls.append(list(cmd))
        sub = cmd[1:3]
        if sub == ["release", "list"]:
            return _done(json.dumps([{"tagName": t} for t in self.releases]))
        if sub == ["release", "view"]:
            return _done(json.dumps({"assets": [{"name": n} for n in self.releases[cmd[3]]]}))
        if sub == ["release", "download"]:
            return _done()
        if sub == ["attestation", "download"]:
            if self.attested:
                (cwd / "sha256-abc.jsonl").write_text("{}\n", encoding="utf-8")
                return _done()
            return _done(code=1, err="none")
        if sub == ["attestation", "verify"]:
            return _done(code=0 if self.verify_ok else 1)
        if sub == ["release", "upload"]:
            return _done()
        raise AssertionError(cmd)


SDIST = "aether_vault-1.0.tar.gz"


def test_dry_run_uploads_nothing(capsys):
    gh = FakeGh({"v1": [SDIST]})
    assert ba.main(["--limit", "1"], run=gh) == 0
    assert "v1: would-upload" in capsys.readouterr().out
    assert not any(c[1:3] == ["release", "upload"] for c in gh.calls)


def test_apply_downloads_verifies_and_uploads(capsys):
    gh = FakeGh({"v1": [SDIST]})
    assert ba.main(["--apply"], run=gh) == 0
    assert "v1: uploaded" in capsys.readouterr().out
    upload = next(c for c in gh.calls if c[1:3] == ["release", "upload"])
    assert upload[4] == ba.bundle_name("v1")


@pytest.mark.parametrize("assets,expected", [
    ([SDIST, "x.intoto.jsonl"], "has-bundle"),
    (["a.whl"], "no-sdist"),
])
def test_releases_that_need_nothing_are_skipped(assets, expected, capsys):
    ba.main(["--apply"], run=FakeGh({"v1": assets}))
    assert f"v1: {expected}" in capsys.readouterr().out


def test_missing_attestation_is_skipped_not_fatal(capsys):
    assert ba.main(["--apply"], run=FakeGh({"v1": [SDIST]}, attested=False)) == 0
    assert "no-attestation" in capsys.readouterr().out


def test_failed_verification_blocks_the_upload(capsys):
    gh = FakeGh({"v1": [SDIST]}, verify_ok=False)
    assert ba.main(["--apply"], run=gh) == 1
    assert "verify-failed" in capsys.readouterr().out
    assert not any(c[1:3] == ["release", "upload"] for c in gh.calls)


def test_gh_failure_is_reported(tmp_path):
    with pytest.raises(RuntimeError):
        ba.list_releases("o/r", 1, lambda cmd, cwd: _done(code=1, err="boom"), tmp_path)
