"""The `system` area below its commands: what a service does when no terminal is there to hear it."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from av_areas.system import contracts
from av_areas.system.service import docs_sync, storage
from av_cli.main import cli
from av_core.errors import AVError
from av_core.operations import Context


def _answers(monkeypatch, *answers):
    asked = []

    def administer(client, method, path, *, what, json=None, params=None, missing=""):
        asked.append((method, path, json))
        return answers[len(asked) - 1]

    monkeypatch.setattr(storage.remote, "administer", administer)
    monkeypatch.setattr(storage.remote, "registry", lambda root: None)
    return asked


def test_a_migration_goes_on_batch_by_batch_and_needs_nobody_to_listen(monkeypatch, tmp_path):
    asked = _answers(monkeypatch, {"moved": 2, "failed": [], "remaining": 1}, {"moved": 1, "failed": [], "remaining": 0})
    done = storage.migrate(contracts.MigrateStorage("bucket", False, 2), Context(root=tmp_path))
    assert done == {"moved": 3, "failed": []} and len(asked) == 2


def test_files_that_cannot_move_end_the_migration_with_their_reason(monkeypatch, tmp_path):
    _answers(monkeypatch, {"moved": 0, "failed": [{"hash": "a", "reason": "gone"}], "remaining": 1},
             {"moved": 0, "failed": [], "remaining": 1})
    with pytest.raises(AVError) as refusal:
        storage.migrate(contracts.MigrateStorage("local", False, 5), Context(root=tmp_path))
    assert refusal.value.code == "validation" and refusal.value.data["failed"][0]["reason"] == "gone"


def test_the_docs_maintenance_outside_a_checkout_is_refused(monkeypatch):
    def outside() -> Path:
        raise docs_sync.NotACheckout("not here")

    monkeypatch.setattr(docs_sync, "find_root", outside)
    with pytest.raises(AVError, match="not here"):
        docs_sync.refresh(contracts.SyncDocs(check=True), Context())


def test_the_device_keys_and_help_are_printed_for_a_person(monkeypatch):
    from av_areas.system.service import device

    monkeypatch.setattr(device, "device_hashes", lambda: {"machine_hash": "ab" * 8, "mac_hash": None})
    shown = CliRunner().invoke(cli, ["device", "id"])
    assert shown.exit_code == 0 and "machine_hash: abab" in shown.output and "could not be read" in shown.output
    assert "Show help for COMMAND" in CliRunner().invoke(cli, ["help", "help"]).output
    for command in (["device", "id"], ["help", "help"]):
        envelope = CliRunner().invoke(cli, ["--output", "json", *command])
        assert envelope.exit_code == 0 and json.loads(envelope.output)["ok"]
