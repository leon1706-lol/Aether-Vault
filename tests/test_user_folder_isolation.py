"""No test may write into the real user folder or reach the developer's registry, whichever name a module was imported
by, and also not from a module-wide fixture, which is set up before any per-test one."""
import importlib
import os
import socket
from pathlib import Path

import pytest


def test_both_module_names_point_into_the_fake_home(isolated_home):
    for name in ("av_engine.fsutil", "python.av_engine.fsutil"):
        assert importlib.import_module(name).USER_CONFIG_DIR == isolated_home / ".aether-vault", name


@pytest.fixture(scope="module")
def seen_by_a_module_fixture():
    from conftest import LIVE_REGISTRY_ALLOWED

    refused = None
    if not LIVE_REGISTRY_ALLOWED:
        try:
            socket.create_connection(("127.0.0.1", 8000), timeout=2).close()
            refused = False
        except ConnectionRefusedError as exc:
            refused = "AV_TEST_LIVE_REGISTRY" in str(exc)
    return {"home": Path.home(), "environment": {name: os.environ.get(name) for name in ("HOME", "USERPROFILE", "APPDATA")},
            "refused": refused}


def test_a_module_fixture_has_the_fake_home_too(seen_by_a_module_fixture):
    real = Path(os.environ["AV_TEST_REAL_HOME"])
    assert seen_by_a_module_fixture["home"] != real
    for name, value in seen_by_a_module_fixture["environment"].items():
        assert value and Path(value) != real, name


def test_a_module_fixture_cannot_reach_the_developers_registry(seen_by_a_module_fixture):
    if seen_by_a_module_fixture["refused"] is None:
        pytest.skip("a live registry was asked for")
    assert seen_by_a_module_fixture["refused"]
