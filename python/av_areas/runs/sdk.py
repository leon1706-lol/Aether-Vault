"""The runs area's methods of `av_sdk.Repo`. Each builds the request and runs the operation the command runs too."""
from __future__ import annotations

from . import area, contracts


class Methods:
    """Needs from the class it is part of: `path` and `_operate(operation, request)`."""

    def run_start(self, name: str | None = None, parent_run_id: str | None = None, *,
                  kind: str = "train", improver_id: str | None = None) -> dict:
        return self._operate(area.START, contracts.StartRun(name=name, parent_run_id=parent_run_id, kind=kind,
                                                            improver_id=improver_id))

    def run_finish(self, *, failed: bool = False, metrics: dict | None = None) -> dict:
        return self._operate(area.FINISH, contracts.FinishRun(failed=failed, metrics=metrics))

    def sweep_create(self, name: str, spec: dict, *, random_k: int | None = None, seed: int = 0) -> dict:
        return self._operate(area.CREATE_SWEEP,
                             contracts.CreateSweep(name=name, spec=spec, random_k=random_k, seed=seed))

    def sweep_run(self, sweep_id: str, *, parallel: int = 1, sandbox: bool = False, dry_run: bool = False,
                  timeout: int | None = None) -> dict:
        return self._operate(area.RUN_SWEEP, contracts.RunSweep(sweep_id=sweep_id, parallel=parallel, sandbox=sandbox,
                                                                dry_run=dry_run, timeout=timeout))

    def card(self, kind: str, ref: str = "HEAD", *, out: str | None = None, commit: bool = False,
             inspect: bool = True) -> dict:
        """Model or data card for `ref`; `out` writes it, `commit=True` also commits the file."""
        return self._operate(area.CARD, contracts.MakeCard(kind=kind, ref=ref, out=out, commit=commit, inspect=inspect))

    def repro_check(self, run_id: str, *, cmd: str | None = None, rtol: float = 1e-6, atol: float = 0.0,
                    metrics: list[str] | None = None, outputs: tuple = (), timeout: int = 3600) -> dict:
        """Re-run `run_id`'s command and compare; raises SDKError(validation) with the report on mismatch."""
        return self._operate(area.CHECK_REPRO, contracts.CheckRepro(
            run_id=run_id, command=cmd, rtol=rtol, atol=atol, metrics=",".join(metrics) if metrics else None,
            outputs=outputs, timeout=timeout))
