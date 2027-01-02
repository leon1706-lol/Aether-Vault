"""What the evaluation area adds to `av_sdk.Repo`."""
from __future__ import annotations

from . import area, contracts


class Methods:
    def canary_run(self, name: str, *, improver_id: str | None = None) -> dict:
        return self._operate(area.RUN_CANARY, contracts.RunCanary(name, improver_id))

    # -- eval registry ---------------------------------------------------------

    def eval_show(self, suite_id: str) -> dict:
        return self._operate(area.SHOW_SUITE, contracts.OneSuite(suite_id))

    def eval_freeze(self, suite_id: str) -> dict:
        return self._operate(area.FREEZE_SUITE, contracts.OneSuite(suite_id))

    def eval_score(self, suite_id: str, *, run_id: str | None = None, score: dict | None = None) -> dict:
        return self._operate(area.SCORE, contracts.ScoreSuite(suite_id, run_id, score))

    def eval_reveal(self, result_id: int) -> dict:
        return self._operate(area.REVEAL, contracts.OneResult(result_id))

    # -- budgets ----------------------------------------------------------------

    def budget_set(self, scope_ref: str, *, scope: str = "run", compute_seconds_limit: float | None = None,
                   storage_bytes_limit: int | None = None, step_limit: int | None = None) -> dict:
        return self._operate(area.SET_BUDGET, contracts.SetBudget(
            scope_ref, scope, compute_seconds_limit, storage_bytes_limit, step_limit))

    def budget_show(self, budget_id: str) -> dict:
        return self._operate(area.SHOW_BUDGET, contracts.OneBudget(budget_id))

    def budget_consume(self, budget_id: str, *, compute_seconds: float = 0, storage_bytes: int = 0, steps: int = 0,
                       auto_stop: bool = False) -> dict:
        """Spend is recorded server-side FIRST either way (never lost); raises `BudgetExhaustedError` (exit 17) if any
        dimension is now over its limit, with `.message` naming the exceeded dimensions. `auto_stop` also stops the
        runs the budget covers."""
        return self._operate(area.SPEND_BUDGET, contracts.SpendBudget(
            budget_id, compute_seconds, storage_bytes, steps, auto_stop))

    # -- reviewer gate ----------------------------------------------------------

    def review_submit(self, target_id: str, decision: str, *, target_type: str = "improver",
                      comment: str | None = None) -> dict:
        return self._operate(area.SUBMIT_REVIEW, contracts.SubmitReview(target_id, decision, target_type, comment))
