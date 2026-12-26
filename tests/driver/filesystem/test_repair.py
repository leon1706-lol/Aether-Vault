"""Self-repair: damaged data is replaced only by sound data, set aside instead of deleted, and reported when lost."""
from __future__ import annotations

import json
import os
import threading
import time

from click.testing import CliRunner

from av_cli import main
from av_driver import api
from av_driver.core import runtime, safemode
from av_driver.fs import repair
from av_driver.rules import repair as rule
from av_sdk import storage

from .test_history import repository  # noqa: F401


def damage(root) -> tuple[str, bytes]:
    opened = storage.open_repository(root)
    digest = opened.resolve("HEAD").files["sub/note.txt"].pieces[0].digest
    path = opened.objects.local_path(digest)
    original = path.read_bytes()
    path.chmod(0o644)
    path.write_bytes(b"rot" + original[3:])
    return digest, original


def test_a_sound_object_is_left_alone_and_a_damaged_one_is_set_aside(repository, tmp_path):  # noqa: F811
    root, _ = repository
    opened = storage.open_repository(root)
    assert all(sound for _, sound in opened.check_objects())
    digest, original = damage(root)
    assert [d for d, sound in opened.check_objects() if not sound] == [digest]
    users = opened.object_users([digest])[digest]
    assert users and users[0]["path"] == "sub/note.txt"
    spare_bad, spare_good = tmp_path / "bad", tmp_path / "good"
    spare_bad.write_bytes(b"not it")
    spare_good.write_bytes(original)
    assert opened.repair_object(digest, [tmp_path / "none", spare_bad, spare_good])
    assert opened.objects.local_path(digest).read_bytes() == original
    aside = list((root / ".av" / "quarantine").iterdir())
    assert len(aside) == 1 and aside[0].read_bytes().startswith(b"rot")
    assert opened.repair_object(digest) and len(list((root / ".av" / "quarantine").iterdir())) == 1


def test_a_pass_repairs_from_the_cache_and_reports_what_is_lost(repository):  # noqa: F811
    root, _ = repository
    api.repair("on")
    repair.remember(str(root))
    repair.remember(str(root))
    repair.remember("/not/there")
    digest, original = damage(root)
    cache = api.open_cache()
    try:
        held = cache.path_of(digest)
        held.parent.mkdir(parents=True, exist_ok=True)
        held.write_bytes(original)
        report = repair.run_pass(cache, throttle=1.0)
    finally:
        cache.close()
    assert report["complete"] and [r["object"] for r in report["repaired"]] == [digest] and not report["lost"]
    held.unlink()  # no spare copy anywhere now
    digest, _ = damage(root)
    report = api.repair("run", str(root))["report"]
    assert [r["object"] for r in report["lost"]] == [digest] and report["lost"][0]["used_by"][0]["path"] == "sub/note.txt"
    assert storage.open_repository(root).objects.local_path(digest).exists() is False  # set aside, not left as if it were fine


def test_it_waits_between_objects_and_stops_when_asked(repository):  # noqa: F811
    root, _ = repository
    waits: list[float] = []
    report = repair.run_pass(roots=[str(root)], sleep=waits.append)
    assert report["complete"] and len(waits) == report["checked"]
    stopped = repair.run_pass(roots=[str(root)], sleep=waits.append, cancelled=lambda: True)
    assert not stopped["complete"] and stopped["checked"] == 1


def test_when_a_pass_is_due(monkeypatch, tmp_path):
    repair.set_on(True)
    monkeypatch.setattr(repair, "on_mains", lambda: True)
    now = time.time()
    assert repair.due(now, False) and not repair.due(now, True)
    repair.run_pass(roots=[])
    assert not repair.due(now, False) and repair.due(now + rule.EVERY + 60, False)
    repair.set_on(False)
    assert not repair.due(now + rule.EVERY + 60, False)
    supplies = tmp_path / "power"
    for name, kind, online in (("AC", "Mains", "0"), ("BAT0", "Battery", "")):
        (supplies / name).mkdir(parents=True)
        (supplies / name / "type").write_text(kind)
        (supplies / name / "online").write_text(online)
    assert not repair.battery_free(supplies) and repair.battery_free(tmp_path / "nothing")
    (supplies / "AC" / "online").write_text("1")
    (supplies / "broken").mkdir()
    assert repair.battery_free(supplies)


def test_the_runtime_starts_it_only_when_due(monkeypatch):
    started = threading.Event()
    monkeypatch.setattr(repair, "run_pass", lambda cancelled=None: started.set())
    monkeypatch.setattr(repair, "due", lambda now, busy: True)
    host = runtime.Runtime()
    host.self_repair(10_000)
    assert started.wait(10)
    host.repairing.join()
    started.clear()
    host.self_repair(10_001)  # looked a moment ago
    assert not started.is_set()
    for n in range(3):
        safemode.record_crash("x", now=n)
    host.self_repair(20_000)
    assert not started.is_set()


def test_the_commands(repository):  # noqa: F811
    root, _ = repository
    runner = CliRunner()
    assert "off" in runner.invoke(main.cli, ["driver", "repair", "off"]).output
    assert "on" in runner.invoke(main.cli, ["driver", "repair", "on"]).output
    damage(root)
    shown = runner.invoke(main.cli, ["driver", "repair", "run", "--repo", str(root)]).output
    assert "1 could not be saved" in shown and "sub/note.txt" in shown
    out = json.loads(runner.invoke(main.cli, ["--output", "json", "driver", "repair", "status"]).output)
    assert out["data"]["report"]["lost"]
    assert os.path.exists(repair.path())


def test_a_paired_computer_is_asked_before_the_registry(repository, tmp_path, monkeypatch):  # noqa: F811
    from av_driver.core import state
    from av_driver.peer import source

    root, _ = repository
    digest, original = damage(root)
    held = tmp_path / "from-a-neighbour"
    held.write_bytes(original)
    asked = []
    assert repair.from_neighbour("p", digest) is None  # nothing paired
    state.enable(["peer"])
    monkeypatch.setattr(source, "active", lambda: True)
    monkeypatch.setattr(source._neighbours, "fetch", lambda project, wanted, folder: asked.append(wanted) or held)
    report = repair.run_pass(roots=[str(root)], throttle=1.0)
    assert asked == [digest] and [r["object"] for r in report["repaired"]] == [digest] and not held.exists()
