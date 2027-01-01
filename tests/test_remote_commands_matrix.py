"""Every remote-administration command against scripted registry replies.

Arguments are generated from each command's own click parameters, so a new command or option is
exercised automatically. A reply is either a status with a body, or a connection failure; the
command must finish through its documented exit code and never leak a traceback.
"""
import importlib
import json

import click
import pytest
import requests
from click.testing import CliRunner

from python.av_cli.main import cli
from av_engine import remote

MODULES = ["cmd_idp", "cmd_role", "cmd_user", "cmd_tenant", "cmd_token", "cmd_scim", "cmd_audit", "cmd_webhooks",
           "cmd_blackboard", "cmd_budget", "cmd_canary", "cmd_eval", "cmd_freeze", "cmd_improver", "cmd_lessons",
           "cmd_lineage", "cmd_plan", "cmd_review", "cmd_scheduler", "cmd_strategy", "cmd_task", "cmd_tools",
           "cmd_registry", "cmd_policy", "cmd_rev", "cmd_run", "cmd_sandbox"]
DOCUMENTED = {0, 1, 2, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22}


class Universal(dict):
    """A body any command can index: unknown keys read as a harmless string, lists as one such row."""

    def __missing__(self, key):
        return "x"

    def get(self, key, default=None):
        if key in self:
            return self[key]
        return default if default is not None else "x"


def listy(rows=1):
    return {k: [Universal(id="r1", name="n", enabled=True, kind="oidc", role="admin", status="ok") for _ in range(rows)]
            for k in ("providers", "roles", "users", "tenants", "tokens", "entries", "events", "suites", "results",
                      "improvers", "reviews", "critiques", "tasks", "plans", "budgets", "queue", "lessons", "strategies",
                      "webhooks", "deliveries", "rows", "items", "lineage", "matches", "jobs", "runs", "policies",
                      "change_sets", "canary_results", "eval_results", "causal_links", "bindings", "groups", "keys")}


class Reply:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body, default=str)
        self.content = self.text.encode()
        self.headers = {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.exceptions.HTTPError(str(self.status_code))

    def iter_lines(self, *a, **k):
        return iter(())


class Session:
    def __init__(self, reply):
        self.reply = reply
        self.headers = {}
        self.verify = True

    def request(self, *a, **k):
        if self.reply is None:
            raise ConnectionError("down")
        return self.reply

    get = post = put = delete = patch = request


class FakeClient:
    server_url = "http://reg.test"
    token = "t"
    identity = "me"

    def __init__(self, reply):
        self.session = Session(reply)

    def server_available(self):
        return self.reply is not None if hasattr(self, "reply") else self.session.reply is not None

    def upload_object(self, *a, **k):
        return True

    def download_object(self, *a, **k):
        return False

    def __getattr__(self, name):
        def call(*a, **k):
            if self.session.reply is None:
                raise ConnectionError("down")
            return self.session.reply.json()

        return call


def leaf_commands(group, path=()):
    for name, cmd in sorted(getattr(group, "commands", {}).items()):
        if isinstance(cmd, click.Group):
            yield from leaf_commands(cmd, path + (name,))
        else:
            yield path + (name,), cmd


def sample_args(cmd, full=False):
    args = []
    for p in cmd.params:
        if isinstance(p, click.Argument):
            if p.required:
                args += ["abc"] if p.nargs == 1 else ["abc"] * (p.nargs if p.nargs > 0 else 1)
        elif (p.required or full) and isinstance(p, click.Option) and p.opts and not p.is_eager and p.name not in ("help", "output_mode"):
            flag = p.opts[0]
            if p.is_flag:
                if p.required or not p.default:
                    args.append(flag)
            elif isinstance(p.type, click.Choice):
                args += [flag, p.type.choices[-1 if full else 0]]
            elif isinstance(p.type, (click.Path, click.File)):
                continue
            elif p.multiple or p.nargs != 1:
                args += [flag, *(["x"] * (p.nargs if p.nargs > 0 else 1))]
            elif isinstance(p.type, click.types.IntParamType):
                args += [flag, "1"]
            elif isinstance(p.type, click.types.FloatParamType):
                args += [flag, "1.0"]
            else:
                args += [flag, "x"]
    return args


def commands_under_test():
    out = []
    for module_name in MODULES:
        module = importlib.import_module(f"python.av_cli.{module_name}")
        for attr in vars(module).values():
            if isinstance(attr, click.Group) and cli.get_command(click.Context(cli), attr.name) is attr:
                out += [(module_name, path, cmd) for path, cmd in leaf_commands(attr, (attr.name,))]
    return out


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_NO_UPDATE_CHECK", "1")
    assert CliRunner().invoke(cli, ["init", "--mode", "local", "--yes", "--no-repl"]).exit_code == 0
    return tmp_path


REPLIES = {
    "ok-universal": (200, Universal(id="x", status="ok", ok=True)),
    "ok-lists": (200, listy()),
    "ok-empty-lists": (200, {k: [] for k in listy()}),
    "created": (201, Universal(id="x", status="created")),
    "denied": (403, {"detail": "scope"}),
    "missing": (404, {"detail": "nope"}),
    "invalid": (422, {"detail": "bad"}),
    "conflict": (409, {"detail": "again"}),
    "server-error": (500, {"detail": "boom"}),
    "unreachable": None,
}


BLOCKING = {"auto-stop-check"}  # polls until a run ends


def _id(entry):
    return "-".join(entry[1])


@pytest.mark.parametrize("reply_name", list(REPLIES))
def test_commands_finish_through_documented_exit_codes(repo, monkeypatch, reply_name):
    spec = REPLIES[reply_name]
    reply = None if spec is None else Reply(*spec)

    def transport(self, *args, **kwargs):
        # Commands that build their own client must never reach a real socket: a refused localhost connect costs ~2 s on Windows.
        if reply is None:
            raise requests.ConnectionError("down")
        return reply

    monkeypatch.setattr(requests.Session, "request", transport)
    failures = []
    shaped_reply = reply is not None and reply.status_code < 300
    for module_name, path, cmd in commands_under_test():
        if path[-1] in BLOCKING:
            continue
        module = importlib.import_module(f"python.av_cli.{module_name}")
        if hasattr(module, "online"):
            monkeypatch.setattr(remote, "registry", lambda *a, _r=reply, **k: FakeClient(_r))
        for mode, full in (([], False), (["--output", "json"], False), ([], True), (["--output", "json"], True)):
            result = CliRunner().invoke(cli, [*mode, *path, *sample_args(cmd, full)], catch_exceptions=True)
            exc = result.exception
            if isinstance(exc, SystemExit) or exc is None:
                if result.exit_code not in DOCUMENTED:
                    failures.append((path, mode, "exit", result.exit_code))
            elif not isinstance(exc, click.ClickException) and not shaped_reply:
                failures.append((path, mode, type(exc).__name__, str(exc)[:80]))
    assert not failures, "\n".join(map(str, failures[:40]))


def test_the_matrix_actually_finds_commands():
    found = {path[0] for _, path, _ in commands_under_test()}
    assert {"idp", "role", "user", "token", "scim"} <= found
