"""C6: a commit retried after a lost response is answered from the daemon's record, never committed twice."""
import json
import time

import pytest
from click.testing import CliRunner

from python.av_cli import daemon as daemon_module
from python.av_engine import daemon_client
from python.av_engine.daemon_protocol import PROTOCOL_VERSION
from python.av_cli.main import cli

INTENT = "ab" * 16


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


def request(server, argv, **kw):
    req = {"protocol": PROTOCOL_VERSION, "cli_version": "t", "token": server.token, "nonce": "n", "argv": argv,
           "cwd": ".", "env": {}, "isatty": {"stdout": False, "stderr": False}, "columns": None}
    req.update(kw)
    return req


def _counting_execute(server, monkeypatch, **fields):
    calls = []

    def execute(req):
        calls.append(req["argv"])
        return daemon_module.build_ok_response(server_nonce_mac="m", stdout=f"commit {len(calls)}\n", stderr="",
                                               exit_code=fields.get("exit_code", 0))

    monkeypatch.setattr(server, "_execute", execute)
    return calls


def test_a_repeated_intent_replays_the_recorded_result_without_running_again(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")
    calls = _counting_execute(server, monkeypatch)
    first = server.handle_request(request(server, ["commit", "-m", "x"], intent_id=INTENT, nonce="one"))
    again = server.handle_request(request(server, ["commit", "-m", "x"], intent_id=INTENT, nonce="two"))
    assert len(calls) == 1 and first["stdout"] == again["stdout"] == "commit 1\n" and again["exit_code"] == 0
    assert again["server_nonce_mac"] != first["server_nonce_mac"]  # bound to the retry's own nonce


def test_a_restarted_daemon_still_knows_the_intent(repo, monkeypatch):
    first = daemon_module.DaemonServer(repo, "t")
    _counting_execute(first, monkeypatch)
    first.handle_request(request(first, ["commit", "-m", "x"], intent_id=INTENT))
    assert INTENT in json.loads((repo / ".av" / daemon_module.INTENT_FILE).read_text())
    second = daemon_module.DaemonServer(repo, "t")
    calls = _counting_execute(second, monkeypatch)
    assert second.handle_request(request(second, ["commit", "-m", "x"], intent_id=INTENT))["stdout"] == "commit 1\n"
    assert calls == []


@pytest.mark.parametrize("intent", [None, "", "not-hex", "AB" * 16, "ab" * 15, 42])
def test_missing_or_malformed_intents_are_ignored(repo, monkeypatch, intent):
    server = daemon_module.DaemonServer(repo, "t")
    calls = _counting_execute(server, monkeypatch)
    extra = {} if intent is None else {"intent_id": intent}
    for _ in range(2):
        server.handle_request(request(server, ["commit", "-m", "x"], **extra))
    assert len(calls) == 2 and not (repo / ".av" / daemon_module.INTENT_FILE).exists()


def test_only_commit_requests_use_intents(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")
    calls = _counting_execute(server, monkeypatch)
    for _ in range(2):
        server.handle_request(request(server, ["status"], intent_id=INTENT))
    assert len(calls) == 2


def test_expired_intents_run_again_and_old_entries_are_pruned(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")
    calls = _counting_execute(server, monkeypatch)
    server.handle_request(request(server, ["commit", "-m", "x"], intent_id=INTENT))
    real = time.time()
    monkeypatch.setattr(daemon_module.time, "time", lambda: real + daemon_module.INTENT_TTL_SECONDS + 1)
    server.handle_request(request(server, ["commit", "-m", "x"], intent_id=INTENT))
    assert len(calls) == 2 and list(server._intents) == [INTENT]


def test_the_store_keeps_only_the_newest_entries(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")
    _counting_execute(server, monkeypatch)
    for i in range(daemon_module.INTENT_KEEP + 5):
        server.handle_request(request(server, ["commit", "-m", "x"], intent_id=f"{i:032x}"))
    assert len(server._intents) == daemon_module.INTENT_KEEP and f"{0:032x}" not in server._intents


def test_error_responses_are_not_recorded_and_a_corrupt_store_is_tolerated(repo, monkeypatch):
    server = daemon_module.DaemonServer(repo, "t")
    server._record_intent(INTENT, {"error": "internal: boom"})
    assert not (repo / ".av" / daemon_module.INTENT_FILE).exists()
    (repo / ".av" / daemon_module.INTENT_FILE).write_text("[1, 2]")
    assert daemon_module.DaemonServer(repo, "t")._load_intents() == {}
    (repo / ".av" / daemon_module.INTENT_FILE).write_text("{oops")
    assert daemon_module.DaemonServer(repo, "t")._load_intents() == {}


def test_an_unwritable_store_never_fails_the_commit(repo, monkeypatch):
    from python.av_engine import fsutil

    server = daemon_module.DaemonServer(repo, "t")
    calls = _counting_execute(server, monkeypatch)
    monkeypatch.setattr(fsutil, "atomic_write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    assert server.handle_request(request(server, ["commit", "-m", "x"], intent_id=INTENT))["exit_code"] == 0
    assert server.handle_request(request(server, ["commit", "-m", "x"], intent_id=INTENT))["stdout"] == "commit 1\n"
    assert len(calls) == 1  # still remembered in memory


# -- client ------------------------------------------------------------------------------------

def test_commit_intent_is_fresh_for_commits_inherited_when_valid_and_absent_otherwise(monkeypatch):
    monkeypatch.delenv("AV_COMMIT_INTENT", raising=False)
    a, b = daemon_client.commit_intent(["commit", "-m", "x"]), daemon_client.commit_intent(["--output", "json", "commit"])
    assert a != b and daemon_client.INTENT_RE.fullmatch(a)
    monkeypatch.setenv("AV_COMMIT_INTENT", INTENT)
    assert daemon_client.commit_intent(["commit"]) == INTENT
    monkeypatch.setenv("AV_COMMIT_INTENT", "junk")
    assert daemon_client.INTENT_RE.fullmatch(daemon_client.commit_intent(["commit"]))
    assert daemon_client.commit_intent(["status"]) is None


def test_branch_tip_follows_the_head_ref_and_tolerates_missing_files(tmp_path):
    assert daemon_client.branch_tip(tmp_path) == ""
    (tmp_path / ".av" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".av" / "HEAD").write_text("ref: refs/heads/main\n")
    assert daemon_client.branch_tip(tmp_path) == ""  # branch has no commit yet
    (tmp_path / ".av" / "refs" / "heads" / "main").write_text("abc123\n")
    assert daemon_client.branch_tip(str(tmp_path)) == "abc123"
    (tmp_path / ".av" / "HEAD").write_text("deadbeef\n")
    assert daemon_client.branch_tip(tmp_path) == "deadbeef"


class _Script:
    """Stands in for `_call_daemon_once`, replaying a list of outcomes and recording the intents it was given."""

    def __init__(self, monkeypatch, outcomes, on_call=None):
        self.outcomes, self.intents, self.on_call = list(outcomes), [], on_call
        monkeypatch.setattr(daemon_client, "_call_daemon_once", self)
        monkeypatch.setattr(daemon_client.time, "sleep", lambda s: None)
        monkeypatch.setattr(daemon_client.daemon_common, "enabled_mode", lambda *a: "auto_spawn")

    def __call__(self, repo_root, version, argv, intent):
        self.intents.append(intent)
        if self.on_call:
            self.on_call(len(self.intents))
        return self.outcomes.pop(0)


OK = ("ok", {"protocol": 1, "stdout": "done\n", "stderr": "", "exit_code": 0})


def test_a_busy_daemon_is_retried_with_the_same_intent(tmp_path, monkeypatch):
    script = _Script(monkeypatch, [("busy", None), ("lost", None), OK])
    assert daemon_client.call_daemon(tmp_path, "t", ["commit", "-m", "x"])["stdout"] == "done\n"
    assert len(script.intents) == 3 and len(set(script.intents)) == 1 and script.intents[0]


def test_a_commit_that_never_answers_but_moved_the_branch_is_not_rerun(tmp_path, monkeypatch):
    (tmp_path / ".av").mkdir()
    (tmp_path / ".av" / "HEAD").write_text("old\n")
    _Script(monkeypatch, [("lost", None)] * daemon_client.INTENT_ATTEMPTS,
            on_call=lambda n: (tmp_path / ".av" / "HEAD").write_text("new\n"))
    response = daemon_client.call_daemon(tmp_path, "t", ["commit", "-m", "x"])
    assert response["exit_code"] == 15 and "Check `av log`" in response["stderr"]


def test_a_commit_that_never_answers_and_changed_nothing_falls_back(tmp_path, monkeypatch):
    script = _Script(monkeypatch, [("lost", None)] * daemon_client.INTENT_ATTEMPTS)
    assert daemon_client.call_daemon(tmp_path, "t", ["commit", "-m", "x"]) is None
    assert len(script.intents) == daemon_client.INTENT_ATTEMPTS


@pytest.mark.parametrize("outcome", ["absent", "error"])
def test_an_absent_or_refusing_daemon_is_not_retried(tmp_path, monkeypatch, outcome):
    script = _Script(monkeypatch, [(outcome, None)])
    assert daemon_client.call_daemon(tmp_path, "t", ["commit", "-m", "x"]) is None and len(script.intents) == 1


def test_other_commands_make_one_attempt_without_an_intent(tmp_path, monkeypatch):
    script = _Script(monkeypatch, [OK])
    assert daemon_client.call_daemon(tmp_path, "t", ["status"])["stdout"] == "done\n"
    assert script.intents == [None]
    script = _Script(monkeypatch, [("lost", None)])
    assert daemon_client.call_daemon(tmp_path, "t", ["status"]) is None and script.intents == [None]


def test_the_intent_travels_with_the_request_frame(monkeypatch, tmp_path):
    sent = []

    class Conn:
        def sendall(self, data):
            sent.append(data)

        def recv(self, n):
            raise OSError("closed")

        def close(self):
            pass

    monkeypatch.setattr(daemon_client, "_read_state", lambda *a: {"endpoint": "x"})
    monkeypatch.setattr(daemon_client, "_read_token", lambda *a: "tok")
    monkeypatch.setattr(daemon_client, "_connect", lambda endpoint: Conn())
    assert daemon_client._call_daemon_once(tmp_path, "t", ["commit"], INTENT) == ("lost", None)
    assert INTENT.encode() in sent[0]
