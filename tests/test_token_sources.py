"""Every command reaches the registry with the same credential `push` uses, not only the one in `.av/config`."""
import re
from pathlib import Path

import pytest

from av_cli import cmd_sync

CLI = Path(__file__).resolve().parent.parent / "python" / "av_cli"


def test_no_command_builds_a_client_from_the_config_token_alone():
    found = [p.name for p in CLI.glob("*.py")
             if re.search(r"VaultClient\([^)]*remote_api_token", p.read_text(encoding="utf-8"))]
    assert found == []


@pytest.mark.parametrize("name", [None, "origin"])
def test_the_default_remote_uses_an_environment_token(tmp_path, monkeypatch, name):
    monkeypatch.setenv("AV_ACCESS_TOKEN", "from-the-environment")
    monkeypatch.setenv("AV_ACCESS_TOKEN_URL", "http://registry.invalid")
    cfg = {"remote_url": "http://registry.invalid", "remote_api_token": "from-the-file"}
    assert cmd_sync._remote_target(tmp_path, cfg, name) == ("http://registry.invalid", "from-the-environment")
