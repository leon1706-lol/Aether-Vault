"""Hostile shapes end as `Damaged` in every source."""
import pytest

from av_integrations import adapters
from av_integrations.adapters.guard import guard
from av_plugin_sdk.base import Source
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.types import Scope


class Broken(Source):
    def inspect(self, location, scope):
        if location == "missing":
            raise NotFound("gone")
        return {}["absent"]

    def revisions(self, scope, after=None):
        yield 1
        int("big")

    def files(self, revision):
        return iter([revision])


def test_shapes_become_damaged_and_typed_errors_stay():
    guard(Broken)
    once = Broken.revisions
    guard(Broken)
    assert Broken.revisions is once
    source = Broken()
    with pytest.raises(Damaged, match="KeyError") as raised:
        source.inspect("here", Scope())
    assert isinstance(raised.value.__cause__, KeyError)
    with pytest.raises(NotFound):
        source.inspect("missing", Scope())
    found = source.revisions(Scope())
    assert next(found) == 1
    with pytest.raises(Damaged, match="ValueError"):
        next(found)
    assert list(source.files("x")) == ["x"]


def test_every_registered_source_is_guarded():
    for name, source in adapters.SOURCES.items():
        assert getattr(source.inspect, "guarded", False), name


def test_an_ollama_manifest_of_the_wrong_shape(tmp_path):
    manifest = tmp_path / "manifests" / "registry.ollama.ai" / "library" / "m" / "latest"
    manifest.parent.mkdir(parents=True)
    (tmp_path / "blobs").mkdir()
    manifest.write_text('{"layers":[{"digest":5,"size":"big"}]}')
    with pytest.raises(Damaged):
        adapters.create("ollama").inspect(str(tmp_path), Scope())
