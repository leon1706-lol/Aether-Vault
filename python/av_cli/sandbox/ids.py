"""Job ids become file names (local, slurm), container names (docker) and pod names (kubernetes),
so one rule is enforced before any driver builds a path or a command from one."""
from __future__ import annotations

import re

from av_engine.exceptions import UnsafePathError

_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")


def validate_job_id(job_id: object) -> str:
    """The id itself, or UnsafePathError (exit 15, `unsafe_path`) when it could escape a directory or a name space."""
    if not isinstance(job_id, str) or not _JOB_ID.match(job_id):
        raise UnsafePathError(f"invalid sandbox job id {str(job_id)[:40]!r}: use 1-63 letters, digits, '_' or '-'")
    return job_id
