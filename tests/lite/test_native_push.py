"""Every answer that makes the native `push` hand over to Python, against a scripted registry (no database)."""
from __future__ import annotations

import json

import pytest

from .test_native_fallbacks import FakeRegistry, attempt, digest, handed_over
from .test_native_net import plain, serve  # noqa: F401 - serve is a fixture
from .test_native_remote import env, pytestmark, run, took_native  # noqa: F401 - env is a fixture


class PushRegistry(FakeRegistry):
    """Accepts a push; `answers` overrides one route's (status, body), `on_commit` runs as a commit arrives."""

    def __init__(self, serve):
        self.answers: dict[str, tuple[str, bytes]] = {}
        self.on_commit = None
        self.sent: list[str] = []
        super().__init__(serve, history=())

    def respond(self, method, target, body):
        route = {("POST", "/api/sync/batch-objects"): "check", ("POST", "/api/commits"): "commit"}.get((method, target))
        if method == "POST" and target.startswith("/api/objects/"):
            route = "upload"
        if method == "PUT" and target.startswith("/api/refs/"):
            route = "ref"
        if route is None:
            return super().respond(method, target, body)
        self.sent.append(route)
        if route == "commit" and self.on_commit:
            self.on_commit()
        ok = {"check": ("200 OK", b'{"found": []}'), "upload": ("201 Created", b""),
              "commit": ("201 Created", b""), "ref": ("200 OK", b"{}")}
        status, answer = self.answers.get(route, ok[route])
        return plain(answer, status)


@pytest.fixture
def pushed(env, tmp_path, serve):
    """A repository with one queued commit and a scripted registry to push it to."""
    registry = PushRegistry(serve)
    repo = tmp_path / "repo"
    repo.mkdir()
    run(env, repo, "init", native=False)
    run(env, repo, "remote", "add", "origin", registry.url, native=False)
    (repo / "a.txt").write_text("alpha\n")
    run(env, repo, "add", ".", native=False)
    run(env, repo, "commit", "--no-upload", "-m", "first")
    return registry, repo, (repo / ".av" / "pending_push").read_text()


def test_a_scripted_push_is_native(env, pushed):
    registry, repo, _ = pushed
    out, trace = run(env, repo, "push")
    assert took_native(trace, "push") and "Pushed 1 commit(s)" in out
    assert registry.sent == ["check", "upload", "commit", "ref"]
    assert "Nothing pending" in run(env, repo, "push")[0]


@pytest.mark.parametrize("route,status,answer,why", [
    ("check", "500 Server Error", b"", "the object check answered 500"),
    ("upload", "409 Conflict", b"", "an upload answered 409"),
    ("commit", "409 Conflict", b'{"error": "commit_conflict"}', "the commit answered 409"),
    ("ref", "409 Conflict", b"{}", "the ref answered 409"),
])
def test_a_refusal_is_handed_over_and_the_queue_kept(env, pushed, route, status, answer, why):
    registry, repo, queued = pushed
    registry.answers[route] = (status, answer)
    handed_over(env, repo, "push", why=why)
    if route != "check":  # without the check Python just uploads everything, and its push succeeds
        assert (repo / ".av" / "pending_push").exists()


def test_an_already_stored_commit_counts_as_delivered(env, pushed):
    registry, repo, _ = pushed
    registry.answers["commit"] = ("409 Conflict", b"Commit already exists")
    assert took_native(run(env, repo, "push")[1], "push")


def test_what_another_process_queued_meanwhile_stays(env, pushed):
    registry, repo, queued = pushed
    queue = repo / ".av" / "pending_push"
    later = {"commit_hash": "f" * 64, "ref_name": None}
    registry.on_commit = lambda: queue.write_text(json.dumps(json.loads(queued) + [later]))
    assert took_native(run(env, repo, "push")[1], "push")
    assert json.loads(queue.read_text()) == [later]


def test_objects_python_must_send(env, pushed):
    registry, repo, queued = pushed
    stored = repo / ".av" / "objects"
    name = digest(b"alpha\r\n" if (repo / "a.txt").read_bytes().endswith(b"\r\n") else b"alpha\n")
    target = stored / name[:2] / name[2:]
    original = target.read_bytes()
    target.write_bytes(b"AVZ\x01" + original)
    handed_over(env, repo, "push", why="a compressed or unreadable object")
    (repo / ".av" / "pending_push").write_text(queued)
    with open(target, "wb") as handle:
        handle.truncate(65 * 1024 * 1024)
    handed_over(env, repo, "push", why="a large object")


def test_repository_states_python_must_handle(env, pushed):
    registry, repo, queued = pushed
    av = repo / ".av"
    queue = av / "pending_push"

    def states(why):
        handed_over(env, repo, "push", why=why)
        queue.write_text(queued)

    queue.write_text("{}")
    states("a damaged push queue")
    queue.write_text(json.dumps([{"commit_hash": "nope", "ref_name": None}]))
    states("an unusual queue entry")
    (av / "env_snapshot.json").write_text("{}")
    states("env_snapshot.json exists")
    (av / "env_snapshot.json").unlink()
    config = json.loads((av / "config").read_text())
    (av / "config").write_text(json.dumps({**config, "remotes": {"cloud": {"url": "http://127.0.0.1:1", "sync": True}}}))
    states("cloud sync is on")
    (av / "config").write_text(json.dumps({**config, "remote_url": "http://10.255.255.1", "remote_api_token": "t"}))
    states("no token over plain http")
    (av / "config").write_text(json.dumps(config))
    assert "handed to Python: AV_RUN_ID is set" in attempt({**env, "AV_RUN_ID": "r"}, repo, "push")


def test_a_layers_checksum_list_goes_with_it(env, tmp_path, serve):
    registry = PushRegistry(serve)
    repo = tmp_path / "repo"
    repo.mkdir()
    run(env, repo, "init", native=False)
    run(env, repo, "remote", "add", "origin", registry.url, native=False)
    run(env, repo, "config", "1", native=False)  # the large-file threshold in MB; layers are split only above it
    size = 17 << 20  # over the size from which a layer gets a list
    header = json.dumps({"w": {"dtype": "U8", "shape": [size], "data_offsets": [0, size]}}).encode()
    (repo / "m.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + bytes(size))
    lists = {**env, "AV_BLOCKLISTS": "on"}
    run(lists, repo, "add", ".", native=False)
    run(lists, repo, "commit", "--no-upload", "-m", "weights")
    commit = next((repo / ".av" / "commits").rglob("*.json"))
    layers = json.loads(commit.read_text())["tree"]["m.safetensors"]["layers"]
    assert any("blocks" in piece for piece in layers)
    out, trace = run(env, repo, "push")
    assert took_native(trace, "push") and "Pushed 1 commit(s)" in out
    assert registry.sent.count("upload") > len(layers)  # every piece, and the list
