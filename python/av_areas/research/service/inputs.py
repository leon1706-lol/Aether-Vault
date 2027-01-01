"""What the research operations share: bad input becomes a refusal, and a report can be recorded."""
from __future__ import annotations

from contextlib import contextmanager

from av_core.errors import AVError
from av_engine.callsite import repository
from av_engine.sci.formats import SciError

from .recording import record_report


@contextmanager
def reading():
    """A bad input file, spec or missing extra is `validation`."""
    try:
        yield
    except (SciError, OSError) as error:
        raise AVError("validation", str(error)) from None


def record(context, domain: str, kind: str, report: dict, metrics: dict, report_path: str) -> str | None:
    """Write the report inside the repository and commit it with its metrics, through the one commit writer."""
    root = repository(context)
    with reading():
        return record_report(root, report, metrics, report_path, f"{domain} {kind}", (f"{domain}:{kind}",))


def fields_of(raw: str | None) -> list[str] | None:
    return [f.strip() for f in raw.split(",") if f.strip()] if raw else None
