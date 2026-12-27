"""The AV Driver package itself: its own version."""
from __future__ import annotations

from pathlib import Path

import av_driver


def test_the_version_comes_from_the_package_metadata_and_matches_the_version_file():
    version_file = Path(av_driver.__file__).resolve().parents[1] / "VERSION"
    assert av_driver.driver_version() == version_file.read_text(encoding="utf-8").strip() == "1.0.0"


def test_without_metadata_the_version_file_of_a_checkout_answers(monkeypatch):
    import importlib.metadata

    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing)
    assert av_driver.driver_version() == "1.0.0"


def test_without_metadata_and_without_a_version_file_it_says_so(monkeypatch):
    import importlib.metadata

    monkeypatch.setattr(importlib.metadata, "version", lambda name: (_ for _ in ()).throw(RuntimeError(name)))
    monkeypatch.setattr(Path, "is_file", lambda self: False)
    assert av_driver.driver_version() == "0.0.0"
