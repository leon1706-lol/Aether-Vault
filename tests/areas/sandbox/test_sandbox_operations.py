"""The sandbox area through `operations.run` and the SDK: the parts no command test reaches."""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from av_areas.sandbox import area, contracts
from av_areas.sandbox.adapters import base
from av_areas.sandbox.service import jobs, queues, replay, replay_policy
from av_cli.main import cli
from av_core import operations
from av_core.errors import AVError
from av_core.jobs import parse_mount
from av_sdk import Repo, SDKError


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def _context(root, **extra):
    return operations.Context(root=root, extra=extra)


def test_the_area_needs_the_tool_manifests_and_names_its_effects():
    assert area.AREA.needs == ("agents", "runs")
    for operation in area.AREA.operations:
        assert operation.id.startswith("sandbox.") and operation.effects


def test_a_mount_is_host_container_and_mode():
    mount = parse_mount("/a:/b")
    assert (mount.host, mount.container, mount.mode) == ("/a", "/b", "ro")
    assert parse_mount("/a:/b:rw").mode == "rw"
    for wrong in ("/a", "/a:/b:zz", "a:b:rw:more"):
        with pytest.raises(AVError) as refused:
            parse_mount(wrong)
        assert refused.value.code == "validation"


def test_a_status_is_not_reported_to_a_registry_that_does_not_answer(repo, monkeypatch):
    monkeypatch.setattr("av_engine.remote.registry", lambda root: SimpleNamespace(server_available=lambda: False))
    jobs.report_status(repo, "j1", "succeeded", 0)  # returns without asking anything


def test_the_sdk_refuses_a_job_id_that_could_leave_its_folder(repo):
    with pytest.raises(SDKError) as refused, Repo(str(repo)) as r:
        r.sandbox_status("../x", driver="local")
    assert refused.value.code == "validation"


def test_a_job_of_the_local_driver_runs_and_keeps_its_output(repo, monkeypatch):
    monkeypatch.setattr(jobs, "report_job", lambda *a: None)
    done = operations.run(area.RUN_JOB, contracts.RunJob((sys.executable, "-c", "print(7)"), "local", "j7"),
                          _context(repo))
    assert done["state"] == "succeeded" and done["isolation"] == "none"
    assert "7" in jobs.logs(contracts.OneJob("j7", "local"), _context(repo))["output"]


def _signed_log(monkeypatch, actions):
    rows = {"action_logs": [{"id": "log", "object_id": "o" * 64}]}
    answer = SimpleNamespace(status_code=200, json=lambda: rows)
    session = SimpleNamespace(get=lambda url, **kw: answer if url.endswith("action-logs")
                              else SimpleNamespace(status_code=404, json=dict))
    client = SimpleNamespace(server_url="http://reg", session=session, server_available=lambda: True,
                             download_object=lambda oid, path: False)
    monkeypatch.setattr("av_engine.remote.registry", lambda root: client)
    monkeypatch.setattr("av_engine.casobj.read_object", lambda root, oid: {"actions": actions})
    monkeypatch.setattr(replay_policy, "log_signer_problem", lambda doc, root: None)


def test_replayed_commands_never_run_without_a_confirmation(repo, monkeypatch):
    _signed_log(monkeypatch, [{"action": "a", "command": ["echo", "1"]}])
    with pytest.raises(AVError, match="needs a confirmation"):
        replay.replay(contracts.ReplayActions("r", True, "docker"), _context(repo))


def test_a_log_without_commands_asks_nothing_and_runs_nothing(repo, monkeypatch):
    _signed_log(monkeypatch, [{"action": "think"}])
    monkeypatch.setattr(base, "get_driver", lambda name, root: SimpleNamespace())
    asked = []
    done = replay.replay(contracts.ReplayActions("r", True, "docker"), _context(repo, confirm=asked.append))
    assert done["executed"] == [] and asked == []


def test_without_a_key_of_its_own_only_listed_keys_are_trusted(repo, monkeypatch):
    monkeypatch.setenv("AV_TRUSTED_KEYS", "ab" * 32 + ",not-a-key")
    assert replay_policy.trusted_keys(repo) == {"ab" * 32}


def test_a_queue_of_a_registry_that_answers_nothing_is_empty(repo, monkeypatch):
    client = SimpleNamespace(server_url="http://reg", server_available=lambda: True,
                             session=SimpleNamespace(get=lambda url, **kw: SimpleNamespace(
                                 status_code=500, json=dict, text="no")))
    monkeypatch.setattr("av_engine.remote.registry", lambda root: client)
    assert queues.jobs(contracts.JobQueue(state="running"), _context(repo)) == {"jobs": []}
    assert queues.runs(contracts.RunQueue(), _context(repo)) == {"queue": []}
    assert json.dumps(queues.runs(contracts.RunQueue("p"), _context(repo)))
