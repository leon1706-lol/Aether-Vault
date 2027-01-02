"""Every migration test has its own user folder and never names the developer's registry."""
from __future__ import annotations

import importlib

import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path_factory, monkeypatch):
    for root in ("av_cli", "python.av_cli"):
        fsutil = importlib.import_module(f"{root}.fsutil")
        monkeypatch.setattr(fsutil, "USER_CONFIG_DIR", tmp_path_factory.mktemp("user"))
        core = importlib.import_module(f"{root}.core")

        def closed(repo_root, extra_config=None, real=core._init_repo_structure):
            real(repo_root, {**(extra_config or {}), "remote_url": "http://127.0.0.1:9"})

        for name in ("core", "cmd_repo", "cmd_sync"):  # the commands bound the name at import
            monkeypatch.setattr(importlib.import_module(f"{root}.{name}"), "_init_repo_structure", closed)
        monkeypatch.setattr(importlib.import_module("av_engine.repo"), "_init_repo_structure", closed)
    monkeypatch.setenv("AV_NO_DAEMON", "1")
    monkeypatch.setenv("AV_AUTHOR", "Ada Lovelace <ada@example.invalid>")
