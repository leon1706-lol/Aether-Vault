"""The preparation benchmark runs every way of doing the work, here on the processor."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("torch")

from av_driver.bench import preparation  # noqa: E402


def test_every_way_is_measured(capsys):
    assert preparation.main(["--device", "cpu", "--runs", "1", "--batches", "2", "--batch", "2", "--side", "16"]) == 0
    found = json.loads(capsys.readouterr().out)["images_per_second"]
    assert len(found) == 4 and all(value > 0 for value in found.values())
