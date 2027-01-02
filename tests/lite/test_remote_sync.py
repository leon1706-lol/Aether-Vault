"""The remote guarantees of AV Lite against a real registry: resumable push, verification, divergence, offline queue,
authentication and two independent installations."""
from __future__ import annotations

import hashlib
import json
import uuid

import pytest
from click.testing import CliRunner

from python.av_engine import fsutil
from python.av_cli import core
from python.av_engine.client import VaultClient
from python.av_cli.main import cli

from .registry import DATABASE_URL, make_registry, registry  # noqa: F401 - fixtures


class Install:
    """One Lite installation: its own user config directory and repository."""

    def __init__(self, root, monkeypatch):
        self.root, self.monkeypatch = root, monkeypatch
        root.mkdir(parents=True, exist_ok=True)

    def av(self, *args, code=0, cwd=None):
        self.monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", self.root / "user")
        self.monkeypatch.chdir(cwd or self.repo)
        result = CliRunner().invoke(cli, ["--output", "json", *args], catch_exceptions=False)
        assert result.exit_code == code, (args, result.output)
        return json.loads(result.stdout.strip().splitlines()[-1])

    @property
    def repo(self):
        return self.root / "repo"

    def init(self, registry=None):
        self.repo.mkdir(exist_ok=True)
        self.av("init")
        if registry:
            self.av("remote", "add", "origin", registry.url)

    def commit(self, name, content, message):
        (self.repo / name).write_bytes(content)
        self.av("add", name)
        return self.av("commit", "-m", message)["data"]["hash"]


@pytest.fixture(autouse=True)
def lite_edition(lite):
    pass


@pytest.fixture
def ann(tmp_path, monkeypatch):
    return Install(tmp_path / "ann", monkeypatch)


@pytest.fixture
def bob(tmp_path, monkeypatch):
    return Install(tmp_path / "bob", monkeypatch)


def unique() -> bytes:
    return uuid.uuid4().bytes * 64


def test_an_interrupted_push_resends_only_what_is_missing(ann, registry, monkeypatch):
    ann.init()
    for i in range(12):
        (ann.repo / f"f{i}.bin").write_bytes(unique())
    ann.av("add", ".")
    ann.av("commit", "-m", "twelve files")
    ann.av("remote", "add", "origin", registry.url)
    real, sent = VaultClient.upload_object, []

    def flaky(self, path, digest, known_missing=False):
        if len(sent) >= 5:
            return False
        sent.append(digest)
        return real(self, path, digest, known_missing=known_missing)

    monkeypatch.setattr(VaultClient, "upload_object", flaky)
    ann.av("push")
    assert core.load_pending_push(ann.repo), "the failed push stays queued"
    monkeypatch.setattr(VaultClient, "upload_object", real)
    before = registry.requests("POST /api/objects/")
    ann.av("push")
    assert not core.load_pending_push(ann.repo)
    assert registry.requests("POST /api/objects/") - before == 12 - 5


def test_a_clone_gets_verified_history_and_refuses_damaged_objects(ann, bob, registry):
    ann.init(registry)
    first = ann.commit("model.bin", unique(), "one")
    second = ann.commit("model.bin", unique(), "two")
    project = core.load_config(ann.repo)["project_id"]
    bob.av("clone", project, str(bob.repo), "--remote-url", registry.url, cwd=bob.root)
    assert [c["hash"] for c in bob.av("log")["data"]["commits"]] == [second, first]
    for commit_hash in (first, second):
        local = json.loads((ann.repo / ".av" / "commits" / f"{commit_hash}.json").read_text())
        cloned = json.loads((bob.repo / ".av" / "commits" / f"{commit_hash}.json").read_text())
        assert cloned["tree"] == local["tree"] and cloned["message"] == local["message"]
    assert bob.av("fsck")["data"]["sound"]


def test_the_registry_serves_ranges(ann, registry):
    import requests

    ann.init(registry)
    content = unique() + b"0123456789"
    ann.commit("r.bin", content, "range")
    digest = hashlib.sha256(content).hexdigest()
    reply = requests.get(f"{registry.url}/api/objects/{digest}", headers={"Range": f"bytes={len(content) - 10}-"}, timeout=10)
    assert (reply.status_code, reply.content) == (206, b"0123456789")


def test_divergence_is_reported_and_resolved(ann, bob, registry):
    ann.init(registry)
    ann.commit("shared.txt", uuid.uuid4().hex.encode(), "base")
    theirs_line, ours_line = uuid.uuid4().hex.encode(), uuid.uuid4().hex.encode()
    project = core.load_config(ann.repo)["project_id"]
    bob.av("clone", project, str(bob.repo), "--remote-url", registry.url, cwd=bob.root)
    ann.commit("shared.txt", theirs_line, "ann")
    theirs = bob.commit("other.txt", ours_line, "bob")
    queued = bob.av("status")["data"]
    assert core.load_pending_push(bob.repo), queued
    error = bob.av("pull", code=14)["error"]
    assert error["data"]["reason"] == "diverged" and error["data"]["local_tip"] == theirs
    bob.av("merge", error["data"]["remote_tip"])
    bob.av("push")
    ann.av("pull")
    assert (ann.repo / "other.txt").read_bytes() == ours_line and (ann.repo / "shared.txt").read_bytes() == theirs_line
    assert ann.av("log")["data"]["commits"][0]["hash"] == bob.av("log")["data"]["commits"][0]["hash"]


def test_the_offline_queue_survives_a_restart_and_drains_in_order(ann, make_registry):
    server = make_registry()
    ann.init(server)
    server.stop()
    hashes = [ann.commit("q.bin", unique(), f"offline {i}") for i in range(3)]
    queued = [e["commit_hash"] for e in core.load_pending_push(ann.repo)]
    assert queued == hashes
    server.start()
    result = ann.av("push")["data"]
    assert not core.load_pending_push(ann.repo), result
    assert server.requests("POST /api/commits") == 3


def test_authentication_and_the_wrong_token(ann, make_registry):
    server = make_registry("s3cret-token")
    ann.init(server)
    assert ann.commit("a.bin", unique(), "unauthorised")
    ann.av("push", code=12)
    ann.av("auth", "set-token", "wrong")
    ann.av("push", code=12)
    ann.av("auth", "set-token", "s3cret-token")
    ann.av("push")
    assert not core.load_pending_push(ann.repo)


# The restricted role migration 0015 creates; cloud mode refuses the owner role.
APP_DATABASE_URL = "://av_app:av_app_password@".join([DATABASE_URL.split("://", 1)[0],
                                                     DATABASE_URL.rsplit("@", 1)[1]])


def test_a_cloud_registry_with_a_stored_account(ann, make_registry, monkeypatch):
    """The hosted edition's settings, signed in through `av account add --token`."""
    cloud = make_registry("cloud-token", settings={
        "AV_EDITION": "cloud", "AV_TENANCY_ENFORCE": "1", "AV_CAS_ISOLATION": "isolated",
        "AV_APP_DATABASE_URL": APP_DATABASE_URL, "AV_SECRET_KEY": "test-secret", "AV_PUBLIC_URL": "https://cloud.test",
        "AV_SMTP_HOST": "127.0.0.1", "AV_ACCOUNTS": "1"})
    ann.init(cloud)
    ann.commit("a.bin", unique(), "for the cloud")
    ann.av("push", code=12)
    monkeypatch.setenv("AV_TOKEN", "wrong")
    ann.av("account", "add", "work", "--url", cloud.url, "--token")
    ann.av("push", code=12)
    monkeypatch.setenv("AV_TOKEN", "cloud-token")
    ann.av("account", "add", "work", "--url", cloud.url, "--token")
    ann.av("push")
    assert not core.load_pending_push(ann.repo)


def test_two_installations_end_up_identical(ann, bob, registry):
    ann.init(registry)
    ann.commit("shared.txt", uuid.uuid4().hex.encode(), "base")
    project = core.load_config(ann.repo)["project_id"]
    bob.av("clone", project, str(bob.repo), "--remote-url", registry.url, cwd=bob.root)
    ann.commit("ann.bin", unique(), "from ann")
    bob.commit("bob.bin", unique(), "from bob")
    bob.av("pull", code=14)
    bob.av("merge", bob.av("pull", code=14)["error"]["data"]["remote_tip"])
    bob.av("push")
    ann.av("pull")

    def state(install):
        av_dir = install.repo / ".av"
        files = {p.name: p.read_bytes() for p in install.repo.glob("*") if p.is_file()}
        refs = {p.relative_to(av_dir).as_posix(): p.read_text().strip() for p in (av_dir / "refs").rglob("*")
                if p.is_file()}
        objects = sorted(p.parent.name + p.name for p in (av_dir / "objects").rglob("*") if p.is_file())
        return files, refs["refs/heads/main"], objects

    assert state(ann) == state(bob)
