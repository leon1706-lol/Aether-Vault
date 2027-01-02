"""The AV Driver operations without any surface: what a frame's hooks give them and what they do when it gives none."""
from __future__ import annotations

import sys
import types

import pytest

from av_areas.system import area, contracts
from av_areas.system.service import (driver_access, driver_base, driver_cache, driver_common, driver_containers, driver_fs,
                                     driver_integration, driver_jobs, driver_peers, driver_registry, driver_serve)
from av_core import operations
from av_core.errors import AVError

SERVICES = (driver_access, driver_base, driver_cache, driver_containers, driver_fs, driver_integration, driver_jobs,
            driver_peers, driver_registry, driver_serve)


def context(**extra) -> operations.Context:
    return operations.Context(extra=extra)


def test_every_driver_operation_names_a_service_that_takes_its_request():
    names = {module.__name__.rsplit(".", 1)[-1] for module in SERVICES}
    assert len(area.DRIVER) > 100
    for operation in area.DRIVER:
        assert operation.run.split(".")[1].partition(":")[0] in names, operation.id
        assert callable(operations.resolve(operation)), operation.id
    assert len({operation.id for operation in area.AREA.operations}) == len(area.AREA.operations)


def test_the_driver_is_imported_when_no_frame_says_how(monkeypatch):
    fake = types.SimpleNamespace(api=types.SimpleNamespace(modules=lambda: [{"name": "fs"}]))
    monkeypatch.setitem(sys.modules, "av_driver", fake)
    assert operations.run(area.DRIVER_MODULES, contracts.Nothing()) == {"modules": [{"name": "fs"}]}
    assert driver_common.api(context(driver=lambda: "the hook's")) == "the hook's"


def test_without_the_package_the_refusal_says_how_to_install_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "av_driver", None)
    with pytest.raises(AVError) as refused:
        operations.run(area.DRIVER_MODULES, contracts.Nothing())
    assert refused.value.code == "driver_required" and "pip install" in refused.value.message


def test_a_main_only_part_is_refused_in_lite_without_a_frame():
    with pytest.raises(AVError) as refused:
        driver_fs._main_only(operations.Context(edition="lite"), "--profile-name", "fs mount")
    assert refused.value.code == "edition_required"
    driver_fs._main_only(operations.Context(edition="main"), "--profile-name", "fs mount")
    asked = []
    driver_fs._main_only(context(main_only=lambda *what: asked.append(what)), "x", "fs receipt", "instead")
    assert asked == [("x", "fs receipt", "instead")]


def test_a_write_back_sync_waits_until_everything_is_sent():
    answers = iter([{"local": ["a"], "unsent_commits": 0}, {"local": [], "unsent_commits": 1},
                    {"local": [], "unsent_commits": 0}])
    driver = types.SimpleNamespace(sync=lambda target: next(answers))
    waited = []
    data = operations.run(area.FS_SYNC, contracts.FsSync("m", wait=True),
                          context(driver=lambda: driver, sleep=waited.append))
    assert data == {"local": [], "unsent_commits": 0} and waited == [1.0, 1.0]


def test_the_registry_is_the_repositorys_when_no_frame_asks(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(driver_registry.remote, "registry", lambda root: ("client", root))
    monkeypatch.setattr(driver_registry.remote, "administer",
                        lambda client, method, path, **kw: sent.append((client, method, path, kw["what"])) or [])
    found = operations.run(area.LIST_ISSUERS, contracts.Nothing(), operations.Context(root=tmp_path))
    assert found == {"issuers": []}
    assert sent == [(("client", tmp_path), "GET", "/api/workload/issuers", "driver workload issuer list")]


def test_a_benchmark_says_nothing_unless_a_frame_listens(monkeypatch):
    from av_driver.bench import report, run

    heard = []
    monkeypatch.setattr(run, "benchmark", lambda quick, runs, say, plan: say("measuring") or {"raw": 1})
    monkeypatch.setattr(report, "markdown", lambda result: "| table |")
    data = operations.run(area.BENCHMARK_DRIVER, contracts.DriverBenchmark(quick=True), context(driver=lambda: None))
    assert data == {"result": {"raw": 1}, "table": "| table |"} and heard == []


def test_releases_are_only_looked_up_by_a_frame_that_can():
    from av_areas.system.service import update

    with pytest.raises(AVError) as refused:
        operations.run(area.CHECK_UPDATE, contracts.Nothing())
    assert refused.value.code == "validation" and "av update" in refused.value.message
    frame = types.SimpleNamespace(list_versions=lambda: ["2.0.0"])
    assert update.versions(contracts.Nothing(), context(updates=frame)) == {"versions": ["2.0.0"]}
