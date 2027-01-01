"""What the sandbox area adds to `av_sdk.Repo`."""
from __future__ import annotations

from av_engine.exceptions import UnsafePathError

from . import area, contracts


class Methods:
    # -- sandbox -----------------------------------------------------------------

    def sandbox_run(self, command: list[str], *, driver: str, job_id: str | None = None,
                    improver_id: str | None = None, mounts=None, network: str = "none",
                    cpu_limit: float | None = None, memory_limit_mb: int | None = None,
                    gpu: bool = False, timeout_secs: int = 3600) -> dict:
        try:
            result = self._operate(area.RUN_JOB, contracts.RunJob(
                tuple(command), driver, job_id, improver_id, tuple(mounts or ()), network, cpu_limit,
                memory_limit_mb, gpu, timeout_secs))
        except UnsafePathError as exc:
            self._fail("validation", str(exc))
        if result["state"] == "failed":
            # as `av sandbox run` ends: a failed job is a failure the caller must handle
            self._fail("validation", f"Sandbox job {result['job_id']} failed: {result['message']}")
        return result

    def sandbox_status(self, job_id: str, *, driver: str) -> dict:
        try:
            return self._operate(area.JOB_STATUS, contracts.OneJob(job_id, driver))
        except UnsafePathError as exc:
            self._fail("validation", str(exc))
