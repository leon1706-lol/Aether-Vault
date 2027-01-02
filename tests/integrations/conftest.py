"""Every test here gets its own user folder, so that no connection of the person running them is read or written."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from python.av_engine import fsutil

sys.path.append(str(Path(__file__).parent))  # the tests here import each other by file name


@pytest.fixture(autouse=True)
def own_user_folder(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("user")
    monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", folder)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    return folder


@pytest.fixture(autouse=True)
def no_audit_line_to_a_registry(monkeypatch):
    """A test run from inside a repository must not write into that repository's registry."""
    from av_integrations.plugins import manager

    monkeypatch.setattr(manager, "_to_registry", lambda record: None)
