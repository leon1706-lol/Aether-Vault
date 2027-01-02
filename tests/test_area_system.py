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


def test_a_backend_action_that_fails_carries_its_answer(monkeypatch):
    from av_areas.system.service import backend

    monkeypatch.setattr(backend, "logs", lambda service, tail: {"ok": False, "message": "no log for engine", "logs": {}})
    with pytest.raises(AVError) as refusal:
        backend.last_lines(contracts.Logs("engine"), Context())
    assert refusal.value.data["logs"] == {} and "no log" in refusal.value.message


def test_a_watch_ends_cleanly_when_nobody_listens(monkeypatch, tmp_path):
    from av_areas.system.service import watch

    def interrupt(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(watch, "_try_start_watchdog", lambda root, pattern: None)
    monkeypatch.setattr(watch.time, "sleep", interrupt)
    done = watch.watch(contracts.Watch("*.ckpt", 0, 0), Context(root=tmp_path))
    assert done == {"reason": "keyboard_interrupt", "commits_made": 0}


def test_the_backend_command_names_the_compose_file_of_this_checkout():
    from av_areas.system.command import backend

    assert backend._compose_file().name.startswith("docker-compose")


def test_a_container_takes_a_folder_by_its_full_path_and_only_the_options_that_were_given():
    from av_areas.system.command.driver import containers
    from av_areas.system.service import driver_containers

    assert driver_containers._repository(".") == {"kind": "local", "root": str(Path.cwd())}
    assert containers._mount_options(guarantee=None, cache_limit="2G") == {"cache_limit": "2G"}


def test_a_driver_command_does_not_swallow_a_failure_it_has_no_code_for():
    from av_cli import driver_frame
    from av_engine.exceptions import AetherVaultException

    def broken():
        raise AetherVaultException("no code")

    with pytest.raises(AetherVaultException, match="no code"):
        driver_frame.guard(broken)


def test_without_a_terminal_the_docker_start_up_says_nothing_and_builds_nothing(capsys):
    from av_areas.system.service import docker

    unheard = docker._Unheard()
    unheard.print_step("Docker is running", status="success")
    unheard.console.print("waiting")
    assert unheard.is_interactive() is False and unheard.confirm("build it?") is False
    assert capsys.readouterr().out == ""
