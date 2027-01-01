"""Every reason the native launcher has for handing a command to Python, and the plain cases against a scripted
registry (no database). Whatever Python then does, the native code must not have touched anything."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import struct
import zlib
from urllib.parse import parse_qs, urlsplit

import pytest

from .test_native_net import Server, plain, serve  # noqa: F401 - serve is a fixture
from .test_native_remote import EXE, env, pytestmark, run  # noqa: F401 - env is a fixture

PROJECT = "0123456789abcdef0123456789abcdef"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def attempt(env, cwd, *args) -> str:
    """Runs `av` whatever it ends with; returns the launcher's trace and Python's messages."""
    import subprocess

    done = subprocess.run([str(EXE), *args], cwd=cwd, env=env, capture_output=True, timeout=120)
    return done.stderr.decode("utf-8", "replace").replace("\r", "")


def handed_over(env, cwd, *args, why: str) -> None:
    trace = attempt(env, cwd, *args)
    assert f"handed to Python: {why}" in trace, trace


#: With no config the default address is localhost:8000, where the developer's own registry may run. The launcher does
#: not look at this; the Python it hands over to loads it.
CLOSE_PORT_8000 = """
import socket
_connect = socket.socket.connect
def connect(self, address):
    if isinstance(address, tuple) and address[1] == 8000:
        raise ConnectionRefusedError("tests do not reach the default registry")
    return _connect(self, address)
socket.socket.connect = connect
"""


def with_port_8000_closed(env: dict, tmp_path) -> dict:
    folder = tmp_path / "closed-port"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(CLOSE_PORT_8000, encoding="utf-8")
    return {**env, "PYTHONPATH": os.pathsep.join([str(folder), env["PYTHONPATH"]])}


class FakeRegistry:
    """One project with one commit per entry of `history` (oldest first), each a {path: bytes} tree."""

    def __init__(self, serve, history=({"a.txt": b"alpha\n", "d/b.bin": b"beta"},), name="fake"):
        self.name, self.objects, self.rows = name, {}, []
        self.projects = [{"project_id": PROJECT, "project_name": name}]
        self.tags, self.health, self.tip_override = {}, 200, None
        for files in history:
            self.add(files)
        self.server = serve(self.respond)
        self.url = self.server.url

    def add(self, files: dict, *, parents=None, change=None, payload=None):
        tree = {}
        for path, data in files.items():
            self.objects[digest(data)] = data
            tree[path] = {"hash": digest(data), "size": len(data), "type": "code", "layers": [], "chunks": []}
        commit = {"parents": [self.rows[-1]["hash"]] if parents is None and self.rows else (parents or []),
                  "author": "x", "timestamp": "2026-01-01T00:00:00+00:00", "message": "m", "tree": tree,
                  "tags": [], "metrics": {}, "project_id": PROJECT, "project_name": self.name}
        if change:
            change(commit)
        data = json.dumps(commit, sort_keys=True).encode()
        row = {"hash": digest(data), "payload": base64.b64encode(zlib.compress(data)).decode(), "signature": None,
               **commit}
        if payload:
            payload(row, data)
        self.rows.append(row)
        return row["hash"]

    def answer(self, value, status="200 OK"):
        return plain(json.dumps(value).encode(), status)

    def respond(self, method, target, body):
        parts = urlsplit(target)
        path, query = parts.path, parse_qs(parts.query)
        tip = self.tip_override or (self.rows[-1]["hash"] if self.rows else None)
        if path == "/api/health":
            return self.answer({"ok": True}, "200 OK" if self.health == 200 else "503 Unavailable")
        if path == "/api/projects":
            return self.answer({"projects": self.projects})
        if path == "/api/refs" and query.get("kind") == ["tag"]:
            return self.answer(self.tags)
        if path == "/api/refs":
            return self.answer({f"{PROJECT}/main": tip} if tip else {})
        if path == f"/api/refs/{PROJECT}/main":
            return self.answer({"commit_hash": tip} if tip else {}, "200 OK" if tip else "404 Not Found")
        if path == "/api/commits":
            return self.answer({"commits": list(reversed(self.rows)), "next_offset": None})
        if path.startswith("/api/objects/"):
            name = path.rsplit("/", 1)[1]
            return plain(self.objects[name]) if name in self.objects else plain(b"", "404 Not Found")
        return plain(b"", "404 Not Found")


def clone(env, tmp_path, registry, target="copy", *extra):
    return attempt(env, tmp_path, "clone", registry.name, target, "--remote-url", registry.url, *extra)


def test_clone_pull_and_fetch_against_the_scripted_registry(env, serve, tmp_path):
    registry = FakeRegistry(serve)
    trace = clone(env, tmp_path, registry, "copy", "--token", "local-token")
    assert "native clone\n" in trace, trace
    copy = tmp_path / "copy"
    assert (copy / "d" / "b.bin").read_bytes() == b"beta"
    assert json.loads((copy / ".av" / "config").read_text())["remote_api_token"] == "local-token"
    assert "native pull\n" in attempt(env, copy, "pull")
    registry.add({"a.txt": b"alpha 2\n", "d/b.bin": b"beta", "c": b"new"})
    assert "native pull\n" in attempt(env, copy, "pull")
    assert (copy / "a.txt").read_bytes() == b"alpha 2\n" and (copy / "c").read_bytes() == b"new"
    shutil.rmtree(copy / ".av" / "objects")
    assert "native fetch\n" in attempt(env, copy, "fetch", "--all")
    assert "native fetch\n" in attempt(env, copy / "d", "fetch", "b.bin", "../a.txt")


def chunked_history(change_info):
    def change(commit):
        change_info(commit["tree"]["a.txt"])

    return change


def test_a_file_in_pieces_is_put_together(env, serve, tmp_path):
    registry = FakeRegistry(serve, history=())
    pieces = [b"first half|", b"second half"]
    for piece in pieces:
        registry.objects[digest(piece)] = piece
    whole = b"".join(pieces)

    def change(commit):
        commit["tree"]["a.txt"] = {
            "hash": digest(whole), "size": len(whole), "type": "artifact", "layers": [],
            "chunks": [{"hash": digest(pieces[1]), "size": len(pieces[1]), "offset": len(pieces[0])},
                       {"hash": digest(pieces[0]), "size": len(pieces[0]), "offset": 0}]}

    registry.add({"a.txt": b""}, change=change)
    assert "native clone\n" in clone(env, tmp_path, registry)
    assert (tmp_path / "copy" / "a.txt").read_bytes() == whole
    entry = json.loads((tmp_path / "copy" / ".av" / "index").read_text())["entries"]["a.txt"]
    assert entry["pointer"] == "a.txt.av-pointer" and len(entry["chunks"]) == 2


@pytest.mark.parametrize("break_it, why", [
    (lambda r: setattr(r, "health", 503), "the registry is not healthy"),
    (lambda r: r.projects.clear(), "no single project of that name"),
    (lambda r: r.projects.extend([{"project_id": "f" * 32, "project_name": r.name}]), "no single project"),
    (lambda r: setattr(r, "tags", {f"{PROJECT}/tags/v1": "0" * 64}), "the registry has a tag to receive"),
    (lambda r: setattr(r, "tip_override", "0" * 64), "the branch tip is not in the history"),
    (lambda r: setattr(r, "rows", []), "no main or master branch"),
    (lambda r: r.add({"x": b"1"}, payload=lambda row, data: row.pop("payload")), "a commit without its hashed bytes"),
    (lambda r: r.add({"x": b"1"}, payload=lambda row, data: row.update(payload="!!!")), "bad payload encoding"),
    (lambda r: r.add({"x": b"1"}, payload=lambda row, data: row.update(hash="0" * 64)), "does not match its hash"),
    (lambda r: r.add({"x": b"1"}, payload=lambda row, data: row.update(hash=digest(b"[1]"),
                     payload=base64.b64encode(zlib.compress(b"[1]")).decode())), "a commit is not an object"),
    (lambda r: r.add({"x": b"1"}, change=lambda c: c.update(tree={"code": {}, "artifacts": {}})),
     "an old tree format"),
    (lambda r: r.add({"../x": b"1"}), "an unsafe path in the tree"),
    (lambda r: r.add({".av/config": b"1"}), "an unsafe path in the tree"),
    (lambda r: (r.add({"x": b"1"}), r.objects.clear()), "could not be downloaded"),
    (lambda r: r.add({"x": b"1"}, change=lambda c: c.update(metrics=json.loads("[" * 150 + "]" * 150))),
     "JSON nested too deeply"),
], ids=lambda value: value if isinstance(value, str) else "")
def test_clone_hands_over_what_it_cannot_vouch_for(env, serve, tmp_path, break_it, why):
    registry = FakeRegistry(serve)
    break_it(registry)
    trace = clone(env, tmp_path, registry)
    assert "handed to Python" in trace and why in trace, trace
    assert not list(tmp_path.glob("*.av-clone-*"))


@pytest.mark.parametrize("args, why", [
    (["clone"], "unexpected arguments"),
    (["clone", "a", "b", "c"], "unexpected arguments"),
    (["clone", "name", "--bogus"], "an option"),
])
def test_clone_arguments_it_does_not_take(env, tmp_path, args, why):
    handed_over({**env, "AV_REMOTE_URL": "http://127.0.0.1:1"}, tmp_path, *args, why=why)


def test_a_lite_clone_that_names_no_registry_stays_in_python(env, tmp_path):
    unnamed = {key: value for key, value in env.items() if key != "AV_REMOTE_URL"}
    out, trace = run(unnamed, tmp_path, "clone", "name", code=15)
    assert "--remote-url" in out + trace and "handed to Python" not in trace
    _, trace = run({**unnamed, "AV_CLIENT_EDITION": "main"}, tmp_path, "clone", code=2)
    assert "unexpected arguments" in trace  # AV Main has a default registry, so native code looks at it


def test_clone_targets_and_tokens(env, serve, tmp_path):
    registry = FakeRegistry(serve)
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "x").write_text("x")
    handed_over(env, tmp_path, "clone", "fake", "full", "--remote-url", registry.url, why="the target is not empty")
    (tmp_path / "empty").mkdir()
    assert "native clone\n" in clone(env, tmp_path, registry, "empty")
    handed_over(env, tmp_path, "clone", "fake", "far", "--remote-url", "http://192.0.2.1:9", "--token", "t",
                why="no token over plain http")
    handed_over({**env, "AV_API_TOKEN": "t"}, tmp_path, "clone", "fake", "far", "--remote-url",
                "http://127.0.0.1.example:9", why="no token over plain http")
    handed_over(env, tmp_path, "clone", "fake", "far", "--remote-url", "ftp://nowhere", why="not an http(s) URL")
    assert not (tmp_path / "far").exists()


@pytest.fixture(scope="module")
def committed(tmp_path_factory):
    """A repository with one commit made by Python, to copy and then damage."""
    import os

    from .test_native_remote import DROPPED, ROOT

    base = tmp_path_factory.mktemp("committed")
    own = {k: v for k, v in os.environ.items() if k not in DROPPED}
    own.update(HOME=str(base / "home"), USERPROFILE=str(base / "home"), AV_CLIENT_EDITION="lite", AV_NO_DAEMON="1",
               AV_NO_NATIVE_NET="1", PYTHONPATH=str(ROOT / "python"), PYTHONUTF8="1")
    repo = base / "repo"
    repo.mkdir()
    (base / "home").mkdir()
    run(own, repo, "init")
    (repo / "a.txt").write_bytes(b"alpha\n")
    run(own, repo, "add", ".")
    run(own, repo, "commit", "-m", "base", "--no-upload")
    return repo


@pytest.fixture
def repo(committed, tmp_path):
    target = tmp_path / "repo"
    shutil.copytree(committed, target)
    (target / ".av" / "journal").unlink(missing_ok=True)
    return target


def configure(repo, **changes):
    path = repo / ".av" / "config"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}, indent=2))


def stage(repo, name="b.txt"):
    entries = json.loads((repo / ".av" / "index").read_text())
    data = name.encode()
    entries["entries"][name] = {"hash": digest(data), "size": len(data), "mtime_ns": 1, "type": "code",
                                "staged": True, "pointer": None}
    (repo / ".av" / "index").write_text(json.dumps(entries, separators=(",", ":")))


def record(body: bytes) -> bytes:
    return struct.pack("<I", len(body)) + hashlib.sha256(body).digest() + body


def journal(repo, *records: bytes):
    (repo / ".av" / "journal").write_bytes(b"".join(records))


def entry(repo, *, hash_=None, ref="refs/heads/main", queue=()):
    tip = (repo / ".av" / "refs" / "heads" / "main").read_text().strip()
    return record(json.dumps({"commit": {"hash": hash_ or tip}, "ref": ref, "old": "", "queue": list(queue)}).encode())


COMMIT = ["commit", "-m", "m", "--no-upload"]


@pytest.mark.parametrize("damage, args, why", [
    (lambda r: (r / ".av" / "run.json").write_text("{}"), COMMIT, "run.json exists"),
    (lambda r: (r / ".av" / "env_snapshot.json").write_text("{}"), COMMIT, "env_snapshot.json exists"),
    (lambda r: (r / ".av" / "merge_state.json").write_text("{}"), COMMIT, "merge_state.json exists"),
    (lambda r: (r / ".av" / "config").unlink(), COMMIT, "no config"),
    (lambda r: configure(r, format=2), COMMIT, "a newer repository format"),
    (lambda r: configure(r, min_client="99.0.0"), COMMIT, "a newer repository format"),
    (lambda r: configure(r, compress="on"), COMMIT, "compression is on"),
    (lambda r: configure(r, remotes={"cloud": {"sync": True, "url": "http://x"}}), COMMIT, "cloud sync is on"),
    (lambda r: configure(r, project_id=""), COMMIT, "no project id"),
    (lambda r: configure(r, remote_url="http://192.0.2.1", remote_api_token="t"), COMMIT, "a token over plain http"),
    (lambda r: (r / ".av" / "HEAD").write_text("0" * 64), COMMIT, "HEAD is detached"),
    (lambda r: (r / ".av" / "refs" / "heads" / "main").write_text("junk"), COMMIT, "an unreadable branch"),
    (lambda r: (r / ".av" / "index").unlink(), COMMIT, "no index"),
    (lambda r: None, COMMIT, "nothing is staged"),
    (lambda r: None, ["commit", "--no-upload"], "no plain message"),
    (lambda r: None, ["commit", "-m", "a\tb", "--no-upload"], "no plain message"),
    (lambda r: None, ["commit", "-m", "m", "--tag", "a\x01b"], "no plain message"),
    (lambda r: None, [*COMMIT, "--amend"], "an option"),
    (lambda r: None, [*COMMIT, "--metric", "novalue"], "an unusual metric"),
    (lambda r: None, [*COMMIT, "--metric", "a'b=1"], "an unusual metric"),
    (lambda r: None, [*COMMIT, "--metric", "a=nan"], "a metric that is not a plain number"),
    (lambda r: None, [*COMMIT, "--metric", "a=1e999"], "a metric that is not a plain number"),
    (lambda r: journal(r, b"torn"), COMMIT, "the journal ends in a torn record"),
    (lambda r: journal(r, entry(r)[:-3]), COMMIT, "the journal ends in a torn record"),
    (lambda r: journal(r, entry(r)[:-1] + b"!"), COMMIT, "the journal is damaged"),
    (lambda r: journal(r, *[entry(r)] * 16), COMMIT, "the journal is due for a checkpoint"),
    (lambda r: journal(r, entry(r, hash_="0" * 64)), COMMIT, "the journal has a commit to recover"),
    (lambda r: (journal(r, entry(r)), (r / ".av" / "refs" / "heads" / "main").write_text("")), COMMIT,
     "the journal has a ref to recover"),
    (lambda r: (journal(r, entry(r, ref="refs/heads/other")),), COMMIT, "the journal has a ref to recover"),
    (lambda r: (journal(r, entry(r, queue=[{"ref_name": "p/main", "remote": "origin"}])),
                (r / ".av" / "pending_push").unlink(missing_ok=True)), COMMIT, "the journal has a queue to recover"),
    (lambda r: None, ["pull"], "no remote or no project id"),
    (lambda r: configure(r, remote_url="http://127.0.0.1:9", format=2), ["pull"], "a newer repository format"),
    (lambda r: configure(r, remote_url="http://127.0.0.1:9", compress="on"), ["pull"], "compression is on"),
    (lambda r: configure(r, remote_url="http://127.0.0.1:9", account="me"), ["pull"], "bound to an account"),
    (lambda r: (configure(r, remote_url="http://127.0.0.1:9"), journal(r, entry(r))), ["pull"],
     "the journal holds commits"),
    (lambda r: (r / ".av" / "config").unlink(), ["pull"], "no config"),
    (lambda r: None, ["pull", "--force"], "an option"),
    (lambda r: (configure(r, remote_url="http://127.0.0.1:9"), (r / ".av" / "HEAD").write_text("0" * 64)), ["pull"],
     "HEAD is detached"),
    (lambda r: (configure(r, remote_url="http://127.0.0.1:9"),
                (r / ".av" / "refs" / "heads" / "main").write_text("")), ["pull"], "no local commit"),
    (lambda r: None, ["fetch"], "no paths"),
    (lambda r: None, ["fetch", "--layer", "x"], "an option"),
    (lambda r: (configure(r, remote_url="http://127.0.0.1:9"),
                (r / ".av" / "refs" / "heads" / "main").write_text("")), ["fetch", "--all"], "no commit yet"),
    (lambda r: (configure(r, remote_url="http://127.0.0.1:9"),
                (r / ".av" / "refs" / "heads" / "main").write_text("1" * 64)), ["fetch", "--all"],
     "the commit file is missing"),
    (lambda r: configure(r, remote_url="http://127.0.0.1:9"), ["fetch", "nothing.txt"], "not a tracked path"),
], ids=lambda value: "" if callable(value) else "-".join(value) if isinstance(value, list) else value)
def test_local_states_it_leaves_to_python(env, repo, tmp_path, damage, args, why):
    damage(repo)
    if why == "no config" and args == ["pull"]:
        env = with_port_8000_closed(env, tmp_path)
    handed_over(env, repo, *args, why=why)


def test_outside_a_repository(env, tmp_path):
    handed_over(env, tmp_path, "pull", why="not a repository")


@pytest.mark.parametrize("name", ["accounts.json", "session.json"])
def test_stored_credentials_are_pythons_business(env, repo, tmp_path, name):
    home = tmp_path / "home" / ".aether-vault"
    home.mkdir(parents=True)
    (home / name).write_text("{}")
    configure(repo, remote_url="http://127.0.0.1:9")
    handed_over(env, repo, "pull", why=f"{name} exists")
    stage(repo)
    handed_over(env, repo, *COMMIT, why=f"{name} exists")


def test_a_signing_key_and_a_run_are_pythons_business(env, repo):
    (repo / ".av" / "keys").mkdir()
    (repo / ".av" / "keys" / "signing.pem").write_text("not a key")
    stage(repo)
    handed_over(env, repo, *COMMIT, why="keys/signing.pem exists")
    handed_over({**env, "AV_RUN_ID": "r"}, repo, *COMMIT, why="AV_RUN_ID is set")


@pytest.mark.parametrize("change, why", [
    (lambda r, repo: setattr(r, "tags", {f"{PROJECT}/tags/v1": "0" * 64}), "the registry has a tag to receive"),
    (lambda r, repo: setattr(r, "rows", []), "no remote branch"),
    (lambda r, repo: setattr(r, "tip_override", "junk"), "no remote tip"),
    (lambda r, repo: setattr(r, "tip_override", "0" * 64), "not a plain fast-forward"),
    (lambda r, repo: r.add({"a.txt": b"2"}, parents=[r.rows[-1]["hash"], "1" * 64]),
     "a merge or a root commit on the way"),
    (lambda r, repo: r.add({"a.txt": b"2"}, parents=[]), "a merge or a root commit on the way"),
    (lambda r, repo: (r.add({"a.txt": b"2"}), (repo / "a.txt").write_bytes(b"mine")), "the working tree has changes"),
    (lambda r, repo: (r.add({"a.txt": b"2", "new": b"n"}), (repo / "new").write_bytes(b"mine")),
     "an untracked file is in the way"),
    (lambda r, repo: r.add({"other": b"o"}), "a file was deleted on the registry"),
    (lambda r, repo: (r.add({"a.txt": b"2"}), (repo / ".av" / "index").write_text(
        json.dumps({**json.loads((repo / ".av" / "index").read_text()), "removed": ["z"]}))), "a removal is staged"),
    (lambda r, repo: (r.add({"a.txt": b"2"}), (repo / ".av" / "index").write_text(
        json.dumps({"entries": {"../z": {}}}))), "an unsafe path in the index"),
    (lambda r, repo: (r.add({"a.txt": b"2"}), (repo / ".av" / "index").unlink()), "no index"),
], ids=lambda value: "" if callable(value) else value)
def test_pull_hands_over_all_but_a_clean_fast_forward(env, serve, tmp_path, change, why):
    registry = FakeRegistry(serve)
    clone(env, tmp_path, registry)
    copy = tmp_path / "copy"
    change(registry, copy)
    trace = attempt(env, copy, "pull")
    assert f"handed to Python: {why}" in trace, trace


def test_a_branch_name_that_needs_escaping(env, serve, repo):
    registry = FakeRegistry(serve)
    configure(repo, remote_url=registry.url, project_id="p p")
    handed_over(env, repo, "pull", why="a branch name that needs escaping")
    configure(repo, project_id="p")
    (repo / ".av" / "HEAD").write_text("ref: refs/heads/ü\n", encoding="utf-8")
    (repo / ".av" / "refs" / "heads" / "ü").write_text("1" * 64)
    handed_over(env, repo, "pull", why="a branch name that needs escaping")
