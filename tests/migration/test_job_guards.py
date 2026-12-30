"""What a worker refuses, and what it asks a hosting service about who had access."""
from __future__ import annotations

import io
import json

import pytest
import requests

from av_cli import core
from av_integrations.migration import access, engine, plan, worker
from av_integrations.migration.state import MigrationError
from av_plugin_sdk.context import Connection


@pytest.mark.parametrize("location", ["", "/etc", "~/x", "./data", "file:///srv/data", "C:\\data"])
def test_a_folder_of_the_worker_needs_leave(monkeypatch, location):
    monkeypatch.delenv("AV_MIGRATION_LOCAL_ROOTS", raising=False)
    with pytest.raises(MigrationError, match="AV_MIGRATION_LOCAL_ROOTS"):
        worker._may_read(location)


@pytest.mark.parametrize("location", ["https://github.com/a/b", "git@github.com:a/b.git", "s3://bucket/x", "org/model"])
def test_an_address_elsewhere_needs_none(monkeypatch, tmp_path, location):
    monkeypatch.chdir(tmp_path)
    worker._may_read(location)


def test_only_below_an_allowed_folder(monkeypatch, tmp_path):
    (tmp_path / "ok").mkdir()
    monkeypatch.setenv("AV_MIGRATION_LOCAL_ROOTS", str(tmp_path / "ok"))
    worker._may_read(str(tmp_path / "ok"))
    worker._may_read(str(tmp_path / "ok" / "project"))
    with pytest.raises(MigrationError):
        worker._may_read(str(tmp_path / "ok" / ".." / "private"))


def test_both_shapes_of_a_plan_read_the_same():
    written = plan.flat({"adapter": "git", "mode": "snapshot"})
    made = plan.flat({"adapter": {"name": "git", "version": "1"}, "options": {"mode": "snapshot"}, "bytes": 3})
    assert written == {"adapter": "git", "mode": "snapshot"}
    assert (made["adapter"], made["mode"], made["bytes"]) == ("git", "snapshot", 3)
    assert plan.flat({})["adapter"] == ""


class Service(requests.Session):
    def __init__(self, rows, status=200):
        super().__init__()
        self.rows, self.status, self.asked = rows, status, []

    def request(self, method, url, **kwargs):
        self.asked.append((url, kwargs["headers"]))
        answer = requests.Response()
        answer.status_code, answer.url = self.status, url
        answer._content, answer._content_consumed = json.dumps(self.rows).encode(), True
        answer.raw = io.BytesIO()
        return answer


@pytest.fixture(autouse=True)
def public_hosts(monkeypatch):
    monkeypatch.setattr(access.Http.__init__.__globals__["remotes_io"], "check_endpoint", lambda *a, **k: None)


@pytest.mark.parametrize("location, adapter, rows, expected, asked", [
    ("https://github.com/o/r.git", "git", [{"login": "ada", "role_name": "admin"}, {"no": 1}],
     ("github", [{"user": "ada", "level": "admin"}]), "api.github.com/repos/o/r/collaborators"),
    ("git@gitlab.com:g/s/p.git", "git", [{"username": "bo", "access_level": 40}, {"username": "cy", "access_level": 99}],
     ("gitlab", [{"user": "bo", "level": "maintainer"}, {"user": "cy", "level": "99"}]),
     "gitlab.com/api/v4/projects/g%2Fs%2Fp/members/all"),
    ("datasets/org/name", "huggingface", [{"username": "di"}],
     ("huggingface", [{"user": "di", "level": ""}]), "huggingface.co/api/organizations/org/members"),
])
def test_members_are_listed(location, adapter, rows, expected, asked):
    service = Service(rows)
    connection = Connection("c", adapter, "", "secret-token")
    platform, members, note = access.listed(location, adapter, connection, session=service)
    assert (platform, members, note) == (*expected, "")
    assert asked in service.asked[0][0] and "secret-token" in str(service.asked[0][1])


def test_a_server_of_your_own_is_named_by_its_connection():
    service = Service([])
    connection = Connection("c", "gitlab", "https://git.example.org", "t")
    assert access.listed("https://git.example.org/a/b", "git", connection, session=service)[0] == "gitlab"
    assert service.asked[0][0].startswith("https://git.example.org/api/v4/")
    enterprise = Connection("c", "github", "https://ghe.example.org", "t")
    access.listed("https://ghe.example.org/a/b", "git", enterprise, session=service)
    assert "ghe.example.org/api/v3/repos/a/b" in service.asked[-1][0]


def test_when_there_is_nobody_to_ask_or_no_leave(monkeypatch):
    assert access.listed("/some/folder", "folder", None) == ("folder", [], "")
    platform, members, note = access.listed("https://github.com/o/r", "git", None)
    assert platform == "github" and not members and "connection" in note
    refused = access.listed("https://github.com/o/r", "git", Connection("c", "github", "", "t"),
                            session=Service({}, 401))
    assert refused[1] == [] and "could not be listed" in refused[2]
    monkeypatch.setattr(access, "MOST", 1)
    many = access.listed("org", "huggingface", None, session=Service([{"username": "a"}, {"username": "b"}]))
    assert [m["user"] for m in many[1]] == ["a"]


def test_without_a_registry_nothing_is_queued(tmp_path):
    core._init_repo_structure(tmp_path, {})
    core.save_config(tmp_path, {**core.load_config(tmp_path), "remote_url": ""})
    engine.queue_for_registry(tmp_path, ["a" * 64], [("refs/heads/main", "a" * 64)])
    assert core.load_pending_push(tmp_path) == []


class _Web:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def head(self, url, **more):
        self.asked.append(url)
        return self.answer

    get = head


def test_a_bucket_says_its_region():
    from types import SimpleNamespace

    from av_integrations.migration import advice

    s3 = _Web(SimpleNamespace(headers={"x-amz-bucket-region": "EU-West-1"}))
    assert advice.bucket_region("s3://data/x", {}, s3) == "eu-west-1" and s3.asked == ["https://s3.amazonaws.com/data"]
    assert advice.bucket_region("s3://data", {"AWS_ENDPOINT_URL": "http://own"}, s3) is None
    assert advice.bucket_region("s3://data", {}, _Web(SimpleNamespace(headers={}))) is None
    google = _Web(SimpleNamespace(status_code=200, json=lambda: {"location": "EU"}))
    assert advice.bucket_region("gs://data", {"GOOGLE_OAUTH_ACCESS_TOKEN": "t"}, google) == "eu"
    assert advice.bucket_region("gs://data", {}, google) is None
    denied = _Web(SimpleNamespace(status_code=403))
    assert advice.bucket_region("gs://data", {"GOOGLE_OAUTH_ACCESS_TOKEN": "t"}, denied) is None
    assert advice.bucket_region("az://data", {}, s3) is None

    def away(*args, **more):
        raise requests.ConnectionError("away")

    assert advice.bucket_region("s3://data", {}, SimpleNamespace(head=away)) is None
