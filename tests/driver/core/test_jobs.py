"""Sealed jobs: exactly the sealed files, a changed or expired job file refused, and a receipt that can be checked later."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner
from jsonschema import Draft202012Validator

from av_cli import main
from av_driver.fs.adapters import default_adapter
from av_driver import api, jobs
from av_driver.errors import DriverError
from av_driver.security import access
from tests.driver.filesystem.test_manager import home, repo  # noqa: F401


def av(*args, code=0):
    result = CliRunner().invoke(main.cli, ["--output", "json", "driver", "job", *args])
    assert result.exit_code == code, (result.output, result.exception)
    return json.loads(result.output) if result.output.strip().startswith("{") else result.output


def check_schema(name, document):
    path = Path(main.__file__).parent / "schemas" / f"{name}.schema.json"
    Draft202012Validator(json.loads(path.read_text(encoding="utf-8"))).validate(document)


def seal(repo, out, *args):  # noqa: F811
    return av("seal", "--repo", str(repo), "--ref", "HEAD", "-o", str(out), *args)["data"]


def test_seal_protects_the_files_and_release_frees_them(home, repo, tmp_path_factory):  # noqa: F811
    out = tmp_path_factory.mktemp("job") / "job.json"
    data = seal(repo, out, "--days", "2")
    assert data["files"] == 1 and not data["signed"]
    bundle = jobs.load(out)
    check_schema("driver-job-1.0", bundle)
    access.create("trainer")
    access.set_rule("trainer", "train", True, "overlay")
    check_schema("driver-access-1.0", json.loads(access.path().read_text(encoding="utf-8")))
    assert bundle["repo"] == str(repo) and bundle["files"][0]["path"] == "a.txt" and bundle["expires"] - bundle["created"] == 172800
    cache = api.open_cache()
    pinned = cache._db.execute("select count(*) from pins where name=?", (jobs.pin_name(bundle["job"]),)).fetchone()[0]
    cache.close()
    assert pinned == 1
    checked = av("verify", str(out), "--repo", str(repo))["data"]
    assert checked["ok"] and checked["files_read"] is None
    assert "not run here yet" in CliRunner().invoke(main.cli, ["driver", "job", "verify", str(out)]).output
    assert av("release", str(out))["data"]["released"]
    cache = api.open_cache()
    assert not cache._db.execute("select 1 from pins").fetchall()
    cache.close()
    assert av("verify", str(out))["data"]["released"]
    with pytest.raises(DriverError, match="released"):
        api.job_run(str(out), ["x"], _open(repo))


def _open(repo):  # noqa: F811
    from av_sdk import storage

    return storage.open_repository(str(repo))


def test_a_changed_job_file_is_refused(home, repo, tmp_path_factory):  # noqa: F811
    out = tmp_path_factory.mktemp("job") / "job.json"
    seal(repo, out)
    original = out.read_text()
    changed = json.loads(original)
    changed["files"][0]["size"] = 1
    out.write_text(json.dumps(changed))
    assert av("verify", str(out), code=26)["ok"] is False
    changed["digest"] = jobs.digest_of(changed)  # recomputed by an attacker: still not what this computer sealed
    out.write_text(json.dumps(changed))
    av("verify", str(out), code=26)
    out.write_text(original)
    av("verify", str(out), "--require-signed", code=26)
    av("verify", str(out), "--signer", "ab", code=26)
    av("verify", str(out.with_name("none.json")), code=15)
    out.with_name("other.json").write_text(json.dumps({"version": 1, "schema": "x"}))
    av("verify", str(out.with_name("other.json")), code=15)
    with pytest.raises(DriverError, match="more than 0"):
        api.job_seal(_open(repo), "local", "HEAD", str(repo), str(out), days=0)


def test_admit_wants_the_same_files_and_a_live_job(home, repo):  # noqa: F811
    snapshot = _open(repo).resolve("HEAD")
    bundle = jobs.build(snapshot, str(repo), 1, now=1000)
    jobs.admit(bundle, snapshot, False, now=1001)
    with pytest.raises(DriverError, match="expired"):
        jobs.admit(bundle, snapshot, False, now=1000 + 86400)
    for files in ([], bundle["files"] * 1 + [{"path": "b", "hash": "0", "size": 1}], [{**bundle["files"][0], "hash": "0"}]):
        with pytest.raises(DriverError, match="exactly the sealed"):
            jobs.admit({**bundle, "files": files}, snapshot, False, now=1001)
    served = {"job": bundle["job"], "files": [{"path": "a.txt", "hash": "0", "commit": bundle["commit"]}]}
    assert jobs.compare_receipt(bundle, served) == ["a.txt was not sealed"]
    assert jobs.compare_receipt(bundle, {"files": []}) == ["the receipt belongs to another job"]


def test_the_command_gets_the_mount_and_its_exit_code_is_passed_on(tmp_path):
    script = "import os,sys; sys.exit(0 if os.environ['AV_JOB_MOUNT'] == sys.argv[1] else 3)"
    assert jobs.run_command([sys.executable, "-c", script, "{mount}"], str(tmp_path)) == 0
    assert jobs.run_command([sys.executable, "-c", "raise SystemExit(7)"], str(tmp_path)) == 7
    with pytest.raises(DriverError, match="cannot start"):
        jobs.run_command([str(tmp_path / "nothing")], str(tmp_path))


@pytest.mark.skipif(default_adapter(None) is None, reason="needs a filesystem driver")
def test_a_job_runs_against_the_sealed_files_and_leaves_a_receipt(home, repo, tmp_path_factory):  # noqa: F811
    folder = tmp_path_factory.mktemp("job")
    out = folder / "job.json"
    api.enable(None)
    api.enable(["fs"])
    seal(repo, out)
    script = "import os,pathlib; pathlib.Path(os.environ['AV_JOB_MOUNT'],'a.txt').read_text(); raise SystemExit(5)"
    try:
        result = CliRunner().invoke(main.cli, ["--output", "json", "driver", "job", "run", str(out), "--", sys.executable, "-c", script])
        assert result.exit_code == 5, (result.output, result.exception)
        data = json.loads(result.output.strip().splitlines()[-1])["data"]
        assert data["files_read"] == 1
        checked = av("verify", str(out), "--repo", str(repo))["data"]
        assert checked["ok"] and checked["files_read"] == 1
        receipt = jobs.receipt_path(out)
        served = json.loads(receipt.read_text())
        served["files"][0]["hash"] = "0"
        receipt.write_text(json.dumps(served))
        av("verify", str(out), code=26)
    finally:
        from av_driver.core import runtime

        runtime.stop_runtime()
