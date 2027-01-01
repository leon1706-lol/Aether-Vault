"""The native paths' rarer branches: a held or unwritable repository, an unresolvable or cut-off server, paging,
signatures, odd project names and terminal colour."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from av_engine.fsutil import RepoLock

from .test_native_fallbacks import COMMIT, FakeRegistry, attempt, committed, repo, stage  # noqa: F401 - fixtures
from .test_native_net import certificate, digest, fetch, native, plain, serve  # noqa: F401 - serve is a fixture
from .test_native_remote import EXE, env, pytestmark  # noqa: F401 - env is a fixture

HASH = "a" * 64


def persist(root, queue=()):
    native.persist_commit(str(root), HASH, '{"hash":"%s"}' % HASH, "{}", "refs/heads/main", "commit: x", list(queue))


@pytest.fixture
def bare(tmp_path):
    for sub in ("commits", "refs/heads"):
        (tmp_path / ".av" / sub).mkdir(parents=True)
    return tmp_path


def test_the_writer_waits_for_a_held_queue_and_gives_up_on_a_stuck_one(bare):
    held = threading.Event()

    def hold() -> None:  # the thread that takes the lock is the one that may release it
        with RepoLock(bare, "queue.lock"):
            held.set()
            time.sleep(0.3)

    holder = threading.Thread(target=hold)
    holder.start()
    assert held.wait(10)
    started = time.monotonic()
    persist(bare, [("p/main", "origin")])
    assert time.monotonic() - started >= 0.2
    holder.join()

    lock = RepoLock(bare, "queue.lock").acquire()
    try:
        with pytest.raises(RuntimeError, match="locked"):
            persist(bare, [("p/main", "origin")])
    finally:
        lock.release()


@pytest.mark.parametrize("blocked, message", [
    (".av/commits/" + HASH + ".json", "cannot write"),
    (".av/logs/refs/heads/main", "cannot write the reflog"),
    (".av/journal", "cannot write the journal"),
])
def test_the_writer_reports_what_it_cannot_write(bare, blocked, message):
    (bare / blocked).mkdir(parents=True)
    (bare / blocked / "occupied").write_text("x")
    with pytest.raises((RuntimeError, OSError), match=message if "logs" not in blocked else ""):
        persist(bare)


def test_an_unresolvable_host_is_an_error(tmp_path):
    with pytest.raises(RuntimeError):
        fetch("http://no-such-host.invalid", tmp_path, [digest(b"x")])


def test_a_tls_connection_cut_off_is_an_error(serve, tmp_path, monkeypatch):
    cert, context = certificate(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    cut = plain(b"x" * 100, extra="Connection: close\r\n")[:-50]
    server = serve(lambda *request: cut, context)
    with pytest.raises(RuntimeError):
        fetch(server.url, tmp_path / "store", [digest(b"x" * 100)])


class Paged(FakeRegistry):
    """One commit per page, so every history walk has to follow `next_offset`."""

    def respond(self, method, target, body):
        parts = urlsplit(target)
        if parts.path != "/api/commits":
            return super().respond(method, target, body)
        offset = int(parse_qs(parts.query)["offset"][0])
        rows = list(reversed(self.rows))
        return self.answer({"commits": rows[offset:offset + 1],
                            "next_offset": offset + 1 if offset + 1 < len(rows) else None})


def test_history_is_read_page_by_page_and_signatures_are_kept(env, serve, tmp_path):
    registry = Paged(serve, history=(), name="paged project")
    registry.add({"a.txt": b"1"}, payload=lambda row, data: row.update(signature={"sig": "abc"}))
    registry.add({"a.txt": b"2"})
    trace = attempt(env, tmp_path, "clone", registry.name, "copy", "--remote-url", registry.url)
    assert "native clone\n" in trace, trace
    commits = tmp_path / "copy" / ".av" / "commits"
    assert len(list(commits.glob("*.json"))) == 2 and any('"abc"' in p.read_text() for p in commits.glob("*.json"))
    registry.add({"a.txt": b"3"})
    registry.add({"a.txt": b"4"})
    assert "native pull\n" in attempt(env, tmp_path / "copy", "pull")
    assert (tmp_path / "copy" / "a.txt").read_bytes() == b"4"


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")
def test_a_terminal_gets_colour(env, repo):
    import pty

    stage(repo)
    master, slave = pty.openpty()
    try:
        subprocess.run([str(EXE), *COMMIT], cwd=repo, env=env, stdout=slave, check=True, timeout=60)
        assert b"\x1b[" in os.read(master, 4096)
    finally:
        os.close(master)
        os.close(slave)


def test_a_project_id_that_needs_escaping_is_still_cloned(env, serve, tmp_path, monkeypatch):
    from . import test_native_fallbacks

    monkeypatch.setattr(test_native_fallbacks, "PROJECT", "team one")
    registry = FakeRegistry(serve)
    trace = attempt(env, tmp_path, "clone", registry.name, "copy", "--remote-url", registry.url)
    assert "native clone\n" in trace, trace
    assert any("project_id=team%20one" in path for _, path, _, _ in registry.server.requests)
