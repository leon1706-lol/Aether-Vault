"""What the agents area adds to `av_sdk.Repo`."""
from __future__ import annotations

from . import area, contracts


class Methods:
    # -- context memory ----------------------------------------------------------

    def handoff_dict(self) -> dict:
        from av_engine.handoff import build_handoff_dict, validate_handoff

        doc = build_handoff_dict(self.path, None)
        # Validate on this read path too, same guarantee as `av context export`/`av handoff`.
        problems = validate_handoff(doc)
        if problems:
            self._fail("validation",
                       "The freshly built .avh document failed validation (this is a "
                       "bug in build_handoff_dict, not your input) — " + "; ".join(problems))
        return doc

    def publish_handoff(self) -> dict:
        """Generates/updates handoff.avh and links it to the active run -- the SDK
        counterpart to `av handoff --publish`. Opt-in and explicit only. Requires an
        active run and a reachable registry; raises SDKError("validation") for either
        failure rather than queuing."""
        from av_engine.handoff import generate_handoff

        run_id = self._run_id()
        if not run_id:
            self._fail("validation", "No active run (run_start() / AV_RUN_ID) — "
                       "publish_handoff() links the .avh to a run.")
        avh_path, _md_path = generate_handoff(self.path, update=True, agent_instructions=None)
        answer = self._operate(area.PUBLISH_HANDOFF, contracts.PublishHandoff(str(avh_path)),
                               client=self._client, run_id=lambda: run_id)
        return {**answer, "path": str(avh_path)}

    # -- improver ---------------------------------------------------------------

    def improver_register(self, *, code_paths=(), prompt_paths=(), tool_schema_paths=(), parent_id: str | None = None,
                          policy_pack_id: str | None = None, sign: bool = True) -> dict:
        return self._operate(area.REGISTER_IMPROVER, contracts.Register(
            tuple(code_paths), tuple(prompt_paths), tuple(tool_schema_paths), parent_id, policy_pack_id, sign))

    def improver_current(self) -> str | None:
        return self._operate(area.CURRENT_IMPROVER, contracts.Nothing())["id"]

    def improver_use(self, improver_id: str) -> dict:
        return self._operate(area.USE_IMPROVER, contracts.OneImprover(improver_id))

    def improver_show(self, improver_id: str) -> dict:
        return self._operate(area.SHOW_IMPROVER, contracts.OneImprover(improver_id))

    def improver_lineage(self, improver_id: str, *, depth: int = 50) -> dict:
        return self._operate(area.IMPROVER_LINEAGE, contracts.Lineage(improver_id, depth))

    def improver_propose(self, diff_text: str, rationale: str, *, risk: str = "low",
                         improver_id: str | None = None) -> dict:
        return self._operate(area.PROPOSE_CHANGE, contracts.Propose(diff_text, rationale, risk, improver_id))

    def improver_review(self, change_set_id: str, decision: str) -> dict:
        """`decision` is `"approved"` or `"rejected"`; it moves the change set on, which `improver_apply()` needs. The
        reviewer gate that `improver_promote()` asks for is `review_submit()`."""
        return self._operate(area.REVIEW_CHANGE, contracts.ReviewChangeSet(change_set_id, decision))

    def improver_apply(self, change_set_id: str) -> dict:
        return self._operate(area.APPLY_CHANGE, contracts.OneChangeSet(change_set_id))

    def improver_promote(self, candidate: str | None = None, *, into_branch: str = "main", force: bool = False,
                         dry_run: bool = False) -> dict:
        """A refusal raises `policy_denied`, or `review_required` when the reviewer gate decided."""
        done = self._operate(area.PROMOTE_IMPROVER, contracts.Promote(candidate, into_branch, force, dry_run))
        if not dry_run and not done["allowed"]:
            self._fail("review_required" if done["rule"] == "require_review" else "policy_denied", done["reason"])
        return done

    def improver_rollback(self, target_id: str | None = None) -> dict:
        return self._operate(area.ROLLBACK_IMPROVER, contracts.Rollback(target_id))

    # -- freeze ---------------------------------------------------------------

    def freeze_status(self) -> dict:
        return self._operate(area.FREEZE_STATUS, contracts.Nothing())

    def freeze_set(self, frozen: bool, *, reason: str | None = None) -> dict:
        return self._operate(area.SET_FREEZE, contracts.SetFreeze(frozen, reason))

    # -- plans --------------------------------------------------------------------

    def plan_create(self, doc: dict) -> dict:
        return self._operate(area.CREATE_PLAN, contracts.CreatePlan(doc))

    def plan_attach(self, plan_id: str, run_id: str) -> dict:
        return self._operate(area.ATTACH_PLAN, contracts.AttachPlan(plan_id, run_id))

    # -- critiques ------------------------------------------------

    def critique_add(self, target_id: str, objection: str, *, target_type: str = "improver") -> dict:
        return self._operate(area.ADD_CRITIQUE, contracts.AddCritique(target_id, objection, target_type))

    def critique_finalize(self, critique_id: str, action: str, *, resolution: str | None = None) -> dict:
        """`action` is `"resolve"` or `"waive"`: waiving means the objection stands and is overridden on purpose (needs
        the `review` right, always audited)."""
        return self._operate(area.FINISH_CRITIQUE, contracts.FinishCritique(critique_id, action, resolution))

    # -- lessons ------------------------------------------------------------------

    def lessons_update(self, doc: dict) -> dict:
        return self._operate(area.UPDATE_LESSONS, contracts.UpdateLessons(doc))

    def lessons_show(self, *, project_id: str | None = None) -> dict | None:
        return self._operate(area.CURRENT_LESSONS, contracts.CurrentLessons(project_id))

    # -- blackboard -----------------------------------------------------------

    def blackboard_post(self, claim: str, *, evidence: list[dict] | None = None) -> dict:
        return self._operate(area.POST_CLAIM, contracts.PostClaim(claim, tuple(evidence or ())))

    def blackboard_resolve(self, entry_id: str) -> dict:
        return self._operate(area.RESOLVE_CLAIM, contracts.OneClaim(entry_id))

    # -- strategy memory --------------------------------------------------------

    def strategy_add(self, technique: str, outcome: str, *, hyperparameters: dict | None = None,
                     data_mix: dict | None = None, run_ids: list[str] | None = None) -> dict:
        return self._operate(area.ADD_STRATEGY, contracts.AddStrategy(
            technique, outcome, hyperparameters, data_mix, tuple(run_ids or ())))

    # -- context memory ---------------------------------------------------------

    def context_note(self, note: str, agent: str | None = None) -> dict:
        return self._operate(area.ADD_NOTE, contracts.Note(note, agent))

    # -- tool manifests -----------------------------------------------------------

    def tool_manifest_set(self, improver_id: str, *, writable_paths=None, network: str | None = None,
                          network_destinations=None, gpu: bool | None = None, publish: bool = False) -> dict:
        return self._operate(area.SET_MANIFEST, contracts.SetManifest(
            improver_id, tuple(writable_paths or ()), network, tuple(network_destinations or ()), gpu, publish))
