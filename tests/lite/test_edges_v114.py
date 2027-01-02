"""Rarely taken branches of this release's code, called directly."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import click

import pytest

from python.av_engine import journal
from python.av_engine import worktree
from python.av_engine import sync
from python.av_engine import tags_sync
from python.av_engine import statcache
from python.av_engine import editions
from python.av_cli import cmd_repo, core
from python.av_engine.client import AuthenticationError, VaultClient
from av_engine.exceptions import AetherVaultException, CorruptStateError
from python.av_engine.integrity import object_is_sound
from av_sdk import Repo
from av_sdk.exceptions import SDKError
from _engine_patch import patch_engine  # noqa: E402


def test_an_object_that_cannot_be_read_is_not_sound(tmp_path):
    assert not object_is_sound(tmp_path, "a" * 64, tmp_path / "missing")


def test_a_damaged_queue_without_a_snapshot_is_removed(tmp_path):
    (tmp_path / ".av").mkdir()
    queue = tmp_path / ".av" / "pending_push"
    queue.write_text("not json")
    journal._recover_queue(tmp_path, [])
    assert not queue.exists()


def test_statcache_cannot_watch_inside_a_skipped_folder():
    class Seen:
        dirs = {"": ["data/", "node_modules/"], "data": ["a.py"]}

    assert statcache._covered(Seen, "data/gone/x.py") and not statcache._covered(Seen, "node_modules/skipped.js")


def test_a_run_over_an_unwatched_tracked_file_is_not_cached(tmp_path, monkeypatch):
    (tmp_path / ".av").mkdir()

    class Seen:
        contents = ('{"entries":{"node_modules/x.js":{}}}',)
        files: dict = {}
        dirs = {"": ["node_modules/"]}

    monkeypatch.setattr(statcache, "_contents", lambda root: Seen.contents)
    request = {"argv": ["status"], "cwd": str(tmp_path), "env": {}, "isatty": {}}
    statcache.save(tmp_path, "status", Seen, request, "out", "", "1.0")
    assert not statcache.cache_file(str(tmp_path), "status").exists()


def test_native_fetch_failures_are_left_to_python(tmp_path, monkeypatch):
    class Broken:
        def download_objects(self, *args):
            raise OSError("no network")

    patch_engine(monkeypatch, "_get_aether_core", lambda: Broken())
    for name in ("AV_NO_NATIVE_NET", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    client = VaultClient("http://localhost:1", "t")
    sync._fetch_natively(tmp_path, client, ["a" * 64, "b" * 64])
    sync._fetch_natively(tmp_path, client, ["a" * 64])  # one object: not worth a new connection


@pytest.mark.parametrize("name", ["AV_NO_NATIVE_NET", "HTTPS_PROXY"])
def test_a_setting_the_native_downloader_does_not_honour_keeps_python(tmp_path, monkeypatch, name):
    class Untouchable:
        def download_objects(self, *args):
            raise AssertionError("the native downloader ran")

    patch_engine(monkeypatch, "_get_aether_core", lambda: Untouchable())
    monkeypatch.setenv(name, "1")
    sync._fetch_natively(tmp_path, VaultClient("http://localhost:1", "t"), ["a" * 64, "b" * 64])


def test_the_history_search_stops_once_every_staged_version_is_found(tmp_path):
    commits = tmp_path / ".av" / "commits"
    commits.mkdir(parents=True)
    for name in ("one", "two"):
        (commits / f"{name}.json").write_text('{"tree": {"f": {"hash": "h"}}}', encoding="utf-8")
    idx = SimpleNamespace(entries={"f": {"hash": "h", "staged": True}})
    assert worktree._only_staged(tmp_path, idx, ["f"]) == set()


def test_without_the_extension_a_file_is_assembled_by_python(tmp_path, monkeypatch):
    patch_engine(monkeypatch, "_get_aether_core", lambda: None)
    assert core._assemble_natively(tmp_path, tmp_path, "f", "a" * 64, []) is False


def test_a_rejected_token_leaves_tags_queued(tmp_path, monkeypatch):
    class Client:
        def server_available(self):
            return True

        def delete_tag(self, ref):
            raise AuthenticationError("rejected")

    monkeypatch.setattr(tags_sync, "load_pending_tags", lambda root: [{"name": "best", "delete": True}])
    patch_engine(monkeypatch, "load_pending_push", lambda root: [])
    result = tags_sync.flush_pending_tags(tmp_path, Client(), {"project_id": "p"})
    assert result["pushed"] == 0 and result["queued"] == 1


def test_a_plan_refusal_while_flushing_tags_is_passed_on(tmp_path, monkeypatch):
    class Client:
        def server_available(self):
            return True

        def delete_tag(self, ref):
            error = AuthenticationError("plan ended")
            error.av_code = "plan_required"
            raise error

    monkeypatch.setattr(tags_sync, "load_pending_tags", lambda root: [{"name": "best", "delete": True}])
    patch_engine(monkeypatch, "load_pending_push", lambda root: [])
    with pytest.raises(AuthenticationError, match="plan ended"):
        tags_sync.flush_pending_tags(tmp_path, Client(), {"project_id": "p"})


def test_lite_starts_no_services_on_reconnect(tmp_path, monkeypatch):
    monkeypatch.setattr(editions, "is_lite", lambda: True)
    assert cmd_repo._reconnect_existing_repo(tmp_path, {}) is None


def test_checkout_fetches_a_commit_the_repository_does_not_have(tmp_path):
    Repo.init(tmp_path)

    class Client:
        def server_available(self):
            return True

        def get_commit(self, commit_hash):
            return {"hash": commit_hash, "tree": {}}

    worktree.checkout(tmp_path, Client(), "b" * 64)
    assert (tmp_path / ".av" / "commits" / ("b" * 64 + ".json")).exists()


@pytest.mark.parametrize("error, code", [
    (click.ClickException("bad"), "validation"),
    (AetherVaultException("bad"), "validation"),
    (CorruptStateError("bad"), "validation"),
])
def test_sdk_errors_are_typed(tmp_path, error, code):
    Repo.init(tmp_path)

    def fail():
        raise error

    with pytest.raises(SDKError) as caught:
        Repo(tmp_path)._restoring(fail)
    assert caught.value.code == code


def test_sdk_passes_on_what_it_does_not_know(tmp_path, monkeypatch):
    Repo.init(tmp_path)
    repo = Repo(tmp_path)

    def fail():
        raise KeyError("x")

    with pytest.raises(KeyError):
        repo._restoring(fail)
    from av_engine import artifactdiff

    monkeypatch.setattr(artifactdiff, "compare_commits", lambda *args: (_ for _ in ()).throw(ValueError("no such commit")))
    with pytest.raises(SDKError, match="no such commit"):
        repo.compare()

    def refuse(*args, **kwargs):
        raise SDKError("account_locked", "locked")

    monkeypatch.setattr(repo, "compare", refuse)
    with pytest.raises(SDKError, match="locked"):
        repo.diff_semantic()


def test_a_stale_sdk_edition_table_is_rewritten(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_docs_edges", Path(__file__).parents[2] / "scripts" / "build_docs.py")
    docs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(docs)
    page = tmp_path / "sdk.md"
    page.write_bytes(b"stale")
    monkeypatch.setattr(docs, "SDK_PAGE", page)
    monkeypatch.setattr(docs, "sdk_expected", lambda text: "fresh")
    for name in ("MKDOCS", "README"):  # copies: writing mode must not touch the checkout
        copy = tmp_path / getattr(docs, name).name
        copy.write_bytes(getattr(docs, name).read_bytes())
        monkeypatch.setattr(docs, name, copy)
    monkeypatch.setattr(docs, "expected_files", lambda: {})
    docs.main(["--check"])
    assert page.read_bytes() == b"stale"
    docs.main([])
    assert page.read_bytes() == b"fresh"
