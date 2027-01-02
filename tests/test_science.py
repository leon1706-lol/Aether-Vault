"""`av_areas.research.command.science`: what the research heads share."""
from __future__ import annotations

import pytest

from av_areas.research.service import recording
from av_areas.research.command import science
from av_engine.sci.formats import SciError


def test_bad_input_ends_the_command_as_validation():
    assert science.science(lambda: 3) == 3
    for error in (SciError("bad spec"), FileNotFoundError("no such file")):
        def fail_with(error=error):
            raise error

        with pytest.raises(SystemExit) as caught:
            science.science(fail_with)
        assert caught.value.code == 15


def test_a_report_is_recorded_under_its_domain(repo, monkeypatch):
    seen = []
    monkeypatch.setattr(recording, "record_report", lambda *args: seen.append(args) or "abc")
    assert science.record_result("quant", "cv", {"r": 1}, {"m": 2.0}, "report.json") == "abc"
    assert seen[0][1:] == ({"r": 1}, {"m": 2.0}, "report.json", "quant cv", ("quant:cv",))
