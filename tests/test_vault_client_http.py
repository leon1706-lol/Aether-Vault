"""VaultClient against a scripted session: every status, failure and paging branch."""
import hashlib

import pytest
import requests

from python.av_engine import client as client_mod
from python.av_engine.client import AuthenticationError, ObjectIntegrityError, RefRaceError, VaultClient


class Resp:
    def __init__(self, status=200, data=None, chunks=(), bad_json=False):
        self.status_code, self._data, self.chunks, self.bad_json = status, data, chunks, bad_json

    def json(self):
        if self.bad_json:
            raise ValueError("not json")
        return self._data

    def iter_content(self, chunk_size=0):
        return iter(self.chunks)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Session:
    def __init__(self, *replies):
        self.replies, self.calls, self.headers = list(replies), [], {}

    def _next(self, verb, url, kw):
        self.calls.append((verb, url, kw))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def head(self, url, **kw): return self._next("head", url, kw)
    def get(self, url, **kw): return self._next("get", url, kw)
    def post(self, url, **kw): return self._next("post", url, kw)
    def put(self, url, **kw): return self._next("put", url, kw)
    def delete(self, url, **kw): return self._next("delete", url, kw)
    def close(self): self.closed = True


def make(*replies):
    c = VaultClient("https://srv/", "tok")
    c.session = Session(*replies)
    return c


NET = requests.exceptions.ConnectionError("down")


def test_timeout_override_and_headers(monkeypatch):
    monkeypatch.setenv("AV_HTTP_TIMEOUT", "7.5")
    assert client_mod._default_timeout() == (5.0, 7.5)
    monkeypatch.setenv("AV_HTTP_TIMEOUT", "abc")
    assert client_mod._default_timeout() == (5.0, 120.0)
    assert VaultClient("https://x/", "t").session.headers["Authorization"] == "Bearer t"
    assert "Authorization" not in VaultClient("https://x/").session.headers


def test_context_manager_and_del_close():
    with make(Resp()) as c:
        s = c.session
    assert s.closed
    c = make(Resp())
    del c.session
    c.__del__()


def test_auth_error_everywhere():
    for call in (lambda c: c.object_exists("h"), lambda c: c.get_commit("h"), lambda c: c.get_ref("r"),
                 lambda c: c.push_commit({}), lambda c: c.update_ref("r", "h"), lambda c: c.run_gc(),
                 lambda c: c.list_projects(), lambda c: c.list_commits("p"), lambda c: c.fetch_all_refs(),
                 lambda c: c.batch_check_objects(["a"]), lambda c: c.put_tag("r", "h"), lambda c: c.delete_tag("r"),
                 lambda c: c.get_ref_full("r"), lambda c: c.list_tags("p"), lambda c: c.list_refs()):
        with pytest.raises(AuthenticationError):
            call(make(Resp(401)))


def test_upload_object(tmp_path):
    f = tmp_path / "o"
    f.write_bytes(b"data")
    assert make(Resp(200)).upload_object(f, "h") is True
    c = make(Resp(404), Resp(201))
    assert c.upload_object(f, "h") is True
    assert make(Resp(500)).upload_object(f, "h", known_missing=True) is False
    assert make(NET).upload_object(f, "h") is False


def test_download_object_outcomes(tmp_path):
    body = b"payload"
    h = hashlib.sha256(body).hexdigest()
    dest = tmp_path / "d" / "obj"
    assert make(Resp(200, chunks=[body[:3], body[3:]])).download_object(h, dest) is True
    assert dest.read_bytes() == body
    bad = tmp_path / "bad"
    assert make(Resp(200, chunks=[b"wrong"])).download_object(h, bad) is False
    assert not bad.exists() and not list(tmp_path.glob("bad.tmp*"))
    assert make(Resp(404)).download_object(h, tmp_path / "x") is False
    assert make(NET).download_object(h, tmp_path / "y") is False


def test_exists_and_batch_check():
    assert make(Resp(200)).object_exists("h") is True
    assert make(Resp(404)).object_exists("h") is False
    assert make(NET).object_exists("h") is False
    assert make(Resp()).batch_check_objects([]) == set()
    assert make(Resp(200, {"found": ["a"]})).batch_check_objects(["a", "b"]) == {"a"}
    assert make(Resp(500)).batch_check_objects(["a"]) == set()
    assert make(NET).batch_check_objects(["a"]) == set()


def test_commit_calls():
    assert make(Resp(201)).push_commit({}) is True and make(Resp(409)).push_commit({}) is True
    assert make(Resp(500)).push_commit({}) is False and make(NET).push_commit({}) is False
    assert make(Resp(200, {"a": 1})).get_commit("h") == {"a": 1}
    assert make(Resp(404)).get_commit("h") is None and make(NET).get_commit("h") is None


def test_update_ref_cases():
    assert make(Resp(200)).update_ref("r", "h", expected_hash="e") is True
    assert make(Resp(500)).update_ref("r", "h") is False
    assert make(NET).update_ref("r", "h") is False
    with pytest.raises(RefRaceError) as err:
        make(Resp(409, {"detail": {"current": "cur"}})).update_ref("r", "h", expected_hash="exp")
    assert err.value.current == "cur"
    with pytest.raises(RefRaceError):
        make(Resp(409, bad_json=True)).update_ref("r", "h")


def test_tag_calls():
    assert make(Resp(200)).put_tag("r", "h", meta={"m": 1}, force=True) == "ok"
    assert make(Resp(409, {"detail": {"error": "tag_exists"}})).put_tag("r", "h") == "exists"
    assert make(Resp(409, bad_json=True)).put_tag("r", "h") == "error"
    assert make(Resp(409, {"detail": {"error": "other"}})).put_tag("r", "h") == "error"
    assert make(Resp(500)).put_tag("r", "h") == "error"
    assert make(NET).put_tag("r", "h") == "unreachable"
    assert make(Resp(200)).delete_tag("r") == "ok" and make(Resp(404)).delete_tag("r") == "gone"
    assert make(Resp(500)).delete_tag("r") == "error" and make(NET).delete_tag("r") == "unreachable"
    assert make(Resp(200, {"ref": "r"})).get_ref_full("r") == {"ref": "r"}
    assert make(Resp(404)).get_ref_full("r") is None and make(NET).get_ref_full("r") is None


def test_list_tags_and_get_ref():
    data = {"p/tags/v1": "h1", "p/main": "h2", "p/tags/v2": 5}
    assert make(Resp(200, data)).list_tags("p") == {"p/tags/v1": "h1"}
    assert make(Resp(200, None)).list_tags("p") == {}
    assert make(Resp(500)).list_tags("p") == {}
    assert make(NET).list_tags("p") == {}
    assert make(Resp(200, {"commit_hash": "c"})).get_ref("r") == "c"
    assert make(Resp(404)).get_ref("r") is None and make(NET).get_ref("r") is None


def test_list_refs_pages_and_failures(capsys):
    full = {f"r{i}": "h" for i in range(5000)}
    c = make(Resp(200, full), Resp(200, {"last": "h"}))
    merged = c.list_refs("proj")
    assert len(merged) == 5001 and c.session.calls[1][2]["params"]["offset"] == 5000
    assert make(Resp(500)).list_refs() == {}
    assert make(NET).list_refs() == {}
    assert "Error listing refs" in capsys.readouterr().err


def test_server_available_cache():
    c = make(Resp(200))
    assert c.server_available() is True and c.server_available() is True
    assert len(c.session.calls) == 1
    down = make(NET)
    assert down.server_available() is False


def test_policy_outcome_gc_and_projects(capsys):
    assert make(Resp(200)).report_run_policy_outcome("r", "allow", None) is True
    assert make(NET).report_run_policy_outcome("r", "deny", "rule") is False
    assert make(Resp(200, {"deleted": 1})).run_gc() == {"deleted": 1}
    assert make(Resp(500)).run_gc() is None and make(NET).run_gc() is None
    assert make(Resp(200, {"projects": [{"project_id": "p"}]})).list_projects() == [{"project_id": "p"}]
    assert make(Resp(500)).list_projects() == [] and make(NET).list_projects() == []
    assert make(Resp(200, {"commits": []})).list_commits("p", include_layers=True) == {"commits": []}
    assert make(Resp(500)).list_commits("p") is None and make(NET).list_commits("p") is None
    assert "Error" in capsys.readouterr().err


def test_fetch_all_refs_paging():
    c = make(Resp(200, {"refs": {"a": "1"}, "next_offset": 1000}), Resp(200, {"refs": {"b": "2"}}))
    assert c.fetch_all_refs() == {"a": "1", "b": "2"}
    assert make(Resp(500)).fetch_all_refs() == {}
    assert make(NET).fetch_all_refs() == {}


def test_object_integrity_error_is_an_exception():
    assert issubclass(ObjectIntegrityError, Exception)
