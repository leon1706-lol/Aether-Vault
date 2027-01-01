"""What the research operations share: bad input becomes a refusal, and a report can be recorded."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from av_core.errors import AVError
from av_engine.sci.formats import SciError

from .recording import record_report


@contextmanager
def reading():
    """A bad input file, spec or missing extra is `validation`."""
    try:
        yield
    except (SciError, OSError) as error:
        raise AVError("validation", str(error)) from None


def repository(context) -> Path:
    """The repository of the call. A frame that looks for one only when it is needed gives `context.extra["repo"]`."""
    root = context.root or context.extra.get("repo", lambda: None)()
    if root is None:
        raise AVError("not_a_repo", "Not an Aether-Vault repository. Run 'av init' first.")
    return root


def record(context, domain: str, kind: str, report: dict, metrics: dict, report_path: str) -> str | None:
    """Write the report inside the repository and commit it with its metrics, through the one commit writer."""
    root = repository(context)
    with reading():
        return record_report(root, report, metrics, report_path, f"{domain} {kind}", (f"{domain}:{kind}",))


def fields_of(raw: str | None) -> list[str] | None:
    return [f.strip() for f in raw.split(",") if f.strip()] if raw else None
