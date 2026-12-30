"""A server whose JSON answers have fields missing, doubled, reordered or of another type: the source is still read, or
the error says what is wrong. It is never a crash with a traceback."""
from __future__ import annotations

import copy

import pytest
from av_integrations.core.http import Http
from av_integrations.migration import engine
from av_plugin_sdk.errors import PluginError
from av_plugin_sdk.types import Scope
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from . import test_adapter_labelstudio as labels
from . import test_adapter_lakefs as lakefs
from . import test_adapter_releases as releases

server = lakefs.server
labels_server, releases_server = labels.server, releases.server
HOW = ["missing", "doubled", "reordered", None, 7, "x", [], {}, True, -1]


def places(value, at=()):
    """Every field and list entry of an answer, by its path."""
    for key, inner in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*at, key)
        yield from places(inner, (*at, key))


def bend(value, where: int, how):
    found = list(places(value))
    if not found:
        return value
    value = copy.deepcopy(value)
    *path, last = found[where % len(found)]
    parent = value
    for step in path:
        parent = parent[step]
    if how == "missing":
        del parent[last]
    elif how == "doubled" and isinstance(parent, list):
        parent.insert(last, copy.deepcopy(parent[last]))
    elif how == "reordered" and isinstance(parent[last], list):
        parent[last] = parent[last][::-1]
    else:
        parent[last] = how
    return value


def read_all(source, location):
    try:
        source.inspect(location, Scope())
        for revision in source.revisions(Scope()):
            for item in source.files(revision.id):
                with source.open(item) as stream:
                    stream.read()
    except PluginError as error:
        assert str(error)
    finally:
        source.close()


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.integers(0, 6), st.integers(0, 200), st.sampled_from(HOW))
def test_lakefs(server, which, where, how):
    real, calls = Http.json, []

    def bent(self, path, **kwargs):
        calls.append(path)
        answer = real(self, path, **kwargs)
        return bend(answer, where, how) if len(calls) - 1 == which else answer

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Http, "json", bent)
        patch.setitem(Http.__init__.__kwdefaults__, "sleep", lambda seconds: None)  # no backing off from the fake
        patch.setattr(engine.adapters, "create",
                      lambda name, context=None: lakefs.LakeFsSource(lakefs.context(server)))
        read_all(engine.open_source("lakefs"), "lakefs://repo")


def bent_reading(make, name, location, which, where, how):
    """Read everything once, with the answer number `which` bent."""
    real, calls = Http.json, []

    def bent(self, path, **kwargs):
        calls.append(path)
        answer = real(self, path, **kwargs)
        return bend(answer, where, how) if len(calls) - 1 == which else answer

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Http, "json", bent)
        patch.setitem(Http.__init__.__kwdefaults__, "sleep", lambda seconds: None)
        patch.setattr(engine.adapters, "create", lambda _name, context=None: make())
        read_all(engine.open_source(name), location)


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.integers(0, 6), st.integers(0, 200), st.sampled_from(HOW))
def test_labelstudio(labels_server, which, where, how):
    bent_reading(lambda: labels.LabelStudioSource(labels.context(labels_server)), "labelstudio", "labelstudio://",
                 which, where, how)


@pytest.mark.parametrize("platform", sorted(releases.CASES))
@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.integers(0, 6), st.integers(0, 200), st.sampled_from(HOW))
def test_releases_and_their_neighbours(releases_server, platform, which, where, how):
    source_class, fill, location, defaults = releases.CASES[platform]
    fill(releases_server)
    bent_reading(lambda: source_class(releases.context(releases_server, **defaults)), source_class.__name__, location,
                 which, where, how)
