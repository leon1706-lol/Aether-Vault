"""The process ends without warning while a job is sealed or released: asking again succeeds and nothing stays held."""
from __future__ import annotations

import pytest

from tests.driver.killing import Killed

SEAL = """
import sys
from pathlib import Path
from av_driver import jobs
from av_driver.cache.store import Cache
from av_sdk.storage import Snapshot

work, verb = Path(sys.argv[1]), sys.argv[2]
out = work / "job.json"
cache = Cache(work / "cache", budget_bytes=1 << 20)
bundle = jobs.finish(jobs.build(Snapshot("c" * 64, "main", 0.0, {}), "somewhere", 1), None, out)
job = bundle["job"]
cache.pin(jobs.pin_name(job), "d" * 64)
jobs.release(bundle, cache)
assert jobs._record(job)["released"] and jobs._record(job)["digest"] == bundle["digest"]
assert not cache._db.execute("select 1 from pins").fetchall()
assert jobs.load(out)["digest"] == bundle["digest"] and not list(work.glob("*.tmp*"))
print("done", flush=True)
cache.close()
"""


@pytest.mark.parametrize("name", ["job.mid-seal", "job.before-release"])
def test_killed_while_sealing_or_releasing(tmp_path, monkeypatch, name):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path / "home"))
    program = Killed(SEAL, tmp_path, tmp_path)
    program.kill_then_finish(name)
    assert program.checked() == []
