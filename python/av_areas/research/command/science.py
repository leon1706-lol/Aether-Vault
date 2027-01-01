"""What the research heads (`av aero`, `physics`, `math`, `quant`) share: failing on bad input and recording a report."""
from __future__ import annotations

from typing import Any, Callable

from av_cli.core import ensure_repo, fail


def science(call: Callable[[], Any]) -> Any:
    """Run `call`; a bad input file, spec or missing extra ends the command as `validation`."""
    from av_engine.sci.formats import SciError

    try:
        return call()
    except (SciError, OSError) as error:
        fail(None, "validation", str(error))


def record_result(domain: str, kind: str, report: dict, metrics: dict, report_path: str) -> str | None:
    """Write the report inside the repository and commit it with its metrics, through the one commit writer."""
    from av_areas.research.service.recording import record_report

    return science(lambda: record_report(ensure_repo(), report, metrics, report_path, f"{domain} {kind}",
                                         (f"{domain}:{kind}",)))
