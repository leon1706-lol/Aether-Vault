"""Connections keep secrets sealed or referenced; no output ever holds one."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from click.testing import CliRunner

from python.av_engine import accounts_store
from python.av_cli.main import cli

SECRET = "tok-9f3c1a-very-secret"


def av(*args, stdin=None):
    result = CliRunner().invoke(cli, ["--output", "json", "connection", *args], input=stdin)
    return result, json.loads(result.output.strip().splitlines()[-1])


def test_a_typed_secret_is_sealed_and_never_shown(own_user_folder):
    result, out = av("add", "lab", "--kind", "mlflow", "--secret-stdin", "--option", "team=a", stdin=SECRET + "\n")
    assert result.exit_code == 0, result.output
    assert out["data"]["secret"] == "stored, encrypted" and out["data"]["options"] == {"team": "a"}
    for command in (["show", "lab"], ["list"], ["test", "lab"]):
        result, out = av(*command)
        assert result.exit_code == 0 and SECRET not in result.output, command
    assert SECRET not in (own_user_folder / "accounts.json").read_text(encoding="utf-8")
    assert accounts_store.connection_secret("lab") == SECRET
    assert av("test", "lab")[1]["data"] == {"name": "lab", "secret_readable": True, "has_secret": True, "reachable": None}


def test_references_are_read_at_the_moment_of_use(tmp_path, monkeypatch):
    (tmp_path / "secret.txt").write_text(SECRET + "\n", encoding="utf-8")
    av("add", "e", "--kind", "s3", "--secret-ref", "env:AV_TEST_SECRET")
    av("add", "f", "--kind", "s3", "--secret-ref", f"file:{tmp_path / 'secret.txt'}")
    program = f'command:{sys.executable} -c "print(\'{SECRET}\')"'
    av("add", "c", "--kind", "s3", "--secret-ref", program)
    av("add", "n", "--kind", "s3", "--no-secret")
    monkeypatch.setenv("AV_TEST_SECRET", SECRET)
    assert {accounts_store.connection_secret(name) for name in "efc"} == {SECRET}
    assert accounts_store.connection_secret("n") == ""
    assert av("show", "e")[1]["data"]["secret"] == "env:AV_TEST_SECRET"


@pytest.mark.parametrize("reference,needle", [
    ("env:AV_TEST_UNSET", "is not set"), ("file:/no/such/file", "cannot read"),
    ("command:no-such-program-av", "did not run"),
    (f'command:{sys.executable} -c "raise SystemExit(3)"', "status 3"),
])
def test_a_reference_that_cannot_be_read_says_so(reference, needle):
    av("add", "x", "--kind", "s3", "--secret-ref", reference)
    result, out = av("test", "x")
    assert result.exit_code == 15 and needle in out["error"]["message"]


@pytest.mark.parametrize("args,needle", [
    (["add", "bad name", "--kind", "s3", "--no-secret"], "connection name"),
    (["add", "a", "--kind", "S3 !", "--no-secret"], "kind"),
    (["add", "a", "--kind", "s3"], "no terminal"),
    (["add", "a", "--kind", "s3", "--secret-ref", "vault:x"], "starts with"),
    (["add", "a", "--kind", "s3", "--secret-ref", "env:X", "--no-secret"], "one of"),
    (["add", "a", "--kind", "s3", "--no-secret", "--option", "novalue"], "KEY=VALUE"),
    (["add", "a", "--kind", "s3", "--no-secret", "--url", "http://127.0.0.1:9"], "internal address"),
    (["show", "nothing"], "no connection named"),
    (["remove", "nothing"], "no connection named"),
    (["test", "nothing"], "no connection named"),
])
def test_wrong_input_is_refused(args, needle):
    result, out = av(*args)
    assert result.exit_code == 15, result.output
    assert needle in out["error"]["message"]


def test_the_store_refuses_both_a_secret_and_a_reference():
    with pytest.raises(accounts_store.AccountError):
        accounts_store.add_connection("a", "s3", secret="x", reference="env:X")


def test_replacing_needs_the_word_and_removing_forgets():
    assert av("add", "a", "--kind", "s3", "--no-secret")[0].exit_code == 0
    result, out = av("add", "a", "--kind", "az", "--no-secret")
    assert result.exit_code == 15 and "--replace" in out["error"]["message"]
    assert av("add", "a", "--kind", "az", "--no-secret", "--replace")[1]["data"]["kind"] == "az"
    assert av("remove", "a")[1]["data"] == {"removed": "a"}
    assert av("list")[1]["data"] == {"connections": []}


class Ok(BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):
        Ok.seen.append(self.headers.get("Authorization"))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_testing_an_address_sends_no_secret():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        av("add", "local", "--kind", "mlflow", "--url", url, "--secret-stdin", "--allow-private", stdin=SECRET)
        result, out = av("test", "local")
        assert result.exit_code == 0 and out["data"]["status"] == 204 and Ok.seen == [None]
    finally:
        server.shutdown()
        server.server_close()
    result, out = av("test", "local")
    assert result.exit_code == 15 and "no answer" in out["error"]["message"]


def test_the_text_output(monkeypatch):
    run = lambda *args, **kw: CliRunner().invoke(cli, ["connection", *args], **kw)  # noqa: E731
    assert "No connections" in run("list").output
    assert "Saved connection" in run("add", "a", "--kind", "s3", "--no-secret").output
    assert "(default address)" in run("list").output
    assert "kind: s3" in run("show", "a").output
    assert "nothing asked" in run("test", "a").output
    assert "Removed" in run("remove", "a").output


def test_a_secret_can_be_typed_at_a_terminal(monkeypatch):
    import click

    from python.av_areas.integrations.command import connection as cmd_connection

    monkeypatch.setattr(cmd_connection, "_at_terminal", lambda: True)
    monkeypatch.setattr(click, "prompt", lambda *a, **k: SECRET)
    result = CliRunner().invoke(cli, ["connection", "add", "typed", "--kind", "s3"])
    assert result.exit_code == 0 and SECRET not in result.output
    assert accounts_store.connection_secret("typed") == SECRET


def test_whether_there_is_a_terminal():
    from python.av_areas.integrations.command import connection as cmd_connection

    assert cmd_connection._at_terminal() in (True, False)
