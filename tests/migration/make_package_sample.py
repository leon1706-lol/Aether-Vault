"""Writes `golden/package/source/sample.avpkg` once. The file is kept for good: a later release must still read it."""
from __future__ import annotations

from pathlib import Path

from av_integrations import adapters
from av_integrations.migration import engine, package, plan
from av_plugin_sdk.types import MetricPoint, MetricSeries, RunRecord

from tests.migration.fake_source import Fake, revision


class Sample(Fake):
    history = [revision("one", {"a.txt": b"alpha\n"}), revision("two", {"a.txt": b"beta\n", "d/b.bin": b"\0" * 9},
                                                                parents=("one",), refs=("heads/main", "tags/v1"))]
    records = [RunRecord("r1", "first", "exp", "finished", "2026-01-01T00:00:00+00:00", "", {"lr": 0.1}, {},
                         (MetricSeries("loss", (MetricPoint(1, 0.5),)),))]


adapters.SOURCES["fake"] = Sample
package.write(engine.make_plan("fake://sample", "fake", plan.options()),
              Path(__file__).parent / "golden" / "package" / "source" / "sample.avpkg")
