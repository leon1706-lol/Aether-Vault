"""LocalDriver — real subprocess isolation, synchronous (v1.3.1). Runs `spec.command` as
a real subprocess scoped to `spec.cwd`/`spec.env`. `submit()` BLOCKS until the process
exits or `spec.timeout_secs` elapses, then persists the terminal result.

**Enforcement limits:** enforces `writable_paths` only at the mount-declaration level
(checked before `submit()` runs) -- it CANNOT stop the process from writing elsewhere the
OS user can reach, and CANNOT enforce `network: "none"` at all, since a local subprocess
shares this machine's real network stack. Use `docker` when network isolation matters;
`local` is for trusted, low-risk jobs only: it is a plain process, not a sandbox.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from av_areas.sandbox.adapters.base import FAILED, SUCCEEDED, JobSpec, JobStatus
from av_areas.sandbox.service.ids import validate_job_id


class LocalDriver:
    name = "local"
    isolation = "none"

    def __init__(self, repo_root: Path):
        self.repo_root = Path(repo_root)
        self.jobs_dir = self.repo_root / ".av" / "sandbox" / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def _job_path(self, job_id: str) -> Path:
        return self.jobs_dir / f"{validate_job_id(job_id)}.json"

    def _load(self, job_id: str) -> dict | None:
        path = self._job_path(job_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _save(self, job_id: str, record: dict) -> None:
        from av_engine.fsutil import atomic_write_text

        atomic_write_text(self._job_path(job_id), json.dumps(record, indent=2))

    def submit(self, spec: JobSpec) -> JobStatus:
        validate_job_id(spec.job_id)
        env = {**os.environ, **spec.env}
        cwd = str(spec.cwd) if spec.cwd else str(self.repo_root)
        try:
            proc = subprocess.run(
                spec.command, cwd=cwd, env=env, capture_output=True, text=True,
                timeout=spec.timeout_secs,
            )
            state = SUCCEEDED if proc.returncode == 0 else FAILED
            record = {"job_id": spec.job_id, "state": state, "exit_code": proc.returncode,
                      "output": proc.stdout + proc.stderr}
        except subprocess.TimeoutExpired as exc:
            record = {"job_id": spec.job_id, "state": FAILED, "exit_code": None,
                      "output": (exc.stdout or "") + (exc.stderr or "") + "\n[timed out]"}
        except OSError as exc:
            record = {"job_id": spec.job_id, "state": FAILED, "exit_code": None,
                      "output": f"[failed to launch: {exc}]"}
        self._save(spec.job_id, record)
        return JobStatus(job_id=spec.job_id, state=record["state"],
                         exit_code=record["exit_code"])

    def status(self, job_id: str) -> JobStatus:
        record = self._load(job_id)
        if record is None:
            return JobStatus(job_id=job_id, state=FAILED, message="unknown local job")
        return JobStatus(job_id=job_id, state=record["state"], exit_code=record.get("exit_code"))

    def cancel(self, job_id: str) -> bool:
        # submit() already ran to completion by the time cancel() could be called --
        # nothing in-flight to stop.
        validate_job_id(job_id)
        return False

    def logs(self, job_id: str) -> str:
        record = self._load(job_id)
        return record.get("output", "") if record else ""
