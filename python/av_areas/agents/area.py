"""What the agents area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"agents.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"agents.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


def _registry(verb: str, run: str, takes: type, **more) -> Operation:
    return _changes(verb, run, takes, "network", "writes_registry", **more)


def _asks(verb: str, run: str, takes: type) -> Operation:
    return _reads(verb, run, takes, "network")


REGISTER_IMPROVER = _changes("register_improver", "service.improver:register", contracts.Register, "network",
                             "writes_vault", "writes_registry", repeatable=False)
CURRENT_IMPROVER = _reads("current_improver", "service.improver:current", contracts.Nothing)
USE_IMPROVER = _changes("use_improver", "service.improver:use", contracts.OneImprover, "writes_files")
LIST_IMPROVERS = _asks("list_improvers", "service.improver:listing", contracts.ListImprovers)
SHOW_IMPROVER = _asks("show_improver", "service.improver:show", contracts.OneImprover)
IMPROVER_LINEAGE = _asks("improver_lineage", "service.improver:lineage", contracts.Lineage)
PROPOSE_CHANGE = _changes("propose_change", "service.change_sets:propose", contracts.Propose, "network",
                          "writes_vault", "writes_registry", repeatable=False)
REVIEW_CHANGE = _registry("review_change", "service.change_sets:review", contracts.ReviewChangeSet,
                          repeatable=False)
APPLY_CHANGE = _changes("apply_change", "service.change_sets:apply", contracts.OneChangeSet, "network",
                        "writes_vault", "writes_registry", "writes_files", repeatable=False)
SET_GATE = _changes("set_gate", "service.promotion:set_gate", contracts.SetGate, "writes_files")
LIST_GATES = _reads("list_gates", "service.promotion:gates", contracts.Nothing)
REMOVE_GATE = _changes("remove_gate", "service.promotion:remove_gate", contracts.OneGate, "writes_files")
PROMOTE_IMPROVER = _changes("promote_improver", "service.promotion:promote", contracts.Promote, "network",
                            "writes_files", "writes_registry", repeatable=False)
ROLLBACK_IMPROVER = _changes("rollback_improver", "service.promotion:rollback", contracts.Rollback, "writes_files")
PROPOSE_TASK = _registry("propose_task", "service.planning:propose_task", contracts.ProposeTask, repeatable=False)
LIST_TASKS = _asks("list_tasks", "service.planning:tasks", contracts.ListTasks)
SET_TASK_STATUS = _registry("set_task_status", "service.planning:set_task_status", contracts.SetTaskStatus)
CHECK_PLAN = _reads("check_plan", "service.planning:check_plan", contracts.PlanFile)
CREATE_PLAN = _changes("create_plan", "service.planning:create_plan", contracts.CreatePlan, "network",
                       "writes_vault", "writes_registry", repeatable=False)
SHOW_PLAN = _asks("show_plan", "service.planning:show_plan", contracts.OnePlan)
ATTACH_PLAN = _registry("attach_plan", "service.planning:attach_plan", contracts.AttachPlan)
ADD_STRATEGY = _registry("add_strategy", "service.knowledge:add_strategy", contracts.AddStrategy, repeatable=False)
SEARCH_STRATEGY = _asks("search_strategy", "service.knowledge:search_strategy", contracts.SearchStrategy)
SHOW_STRATEGY = _asks("show_strategy", "service.knowledge:show_strategy", contracts.OneStrategy)
UPDATE_LESSONS = _changes("update_lessons", "service.knowledge:update_lessons", contracts.UpdateLessons, "network",
                          "writes_vault", "writes_registry", repeatable=False)
CURRENT_LESSONS = _asks("current_lessons", "service.knowledge:current_lessons", contracts.CurrentLessons)
SEARCH_LESSONS = _asks("search_lessons", "service.knowledge:search_lessons", contracts.SearchLessons)
POST_CLAIM = _registry("post_claim", "service.knowledge:post_claim", contracts.PostClaim, repeatable=False)
LIST_CLAIMS = _asks("list_claims", "service.knowledge:claims", contracts.ListClaims)
RESOLVE_CLAIM = _registry("resolve_claim", "service.knowledge:resolve_claim", contracts.OneClaim)
ADD_CRITIQUE = _registry("add_critique", "service.knowledge:add_critique", contracts.AddCritique, repeatable=False)
LIST_CRITIQUES = _asks("list_critiques", "service.knowledge:critiques", contracts.ListCritiques)
FINISH_CRITIQUE = _registry("finish_critique", "service.knowledge:finish_critique", contracts.FinishCritique,
                            repeatable=False)
ADD_NOTE = _changes("add_note", "service.context:note", contracts.Note, "writes_files", repeatable=False)
LIST_NOTES = _reads("list_notes", "service.context:notes", contracts.Nothing)
SEARCH_NOTES = _reads("search_notes", "service.context:search", contracts.SearchNotes)
VALIDATE_HANDOFF = _reads("validate_handoff", "service.context:validate", contracts.Nothing)
COMPARE_HANDOFF = _reads("compare_handoff", "service.context:compare", contracts.CompareHandoff)
EXPORT_CONTEXT = _changes("export_context", "service.context:export", contracts.ExportContext, "writes_files")
SHOW_MANIFEST = _reads("show_manifest", "service.tools:show", contracts.OneImprover)
SET_MANIFEST = _changes("set_manifest", "service.tools:set_manifest", contracts.SetManifest, "writes_files",
                        "network", "writes_registry")
VERIFY_MANIFEST = _reads("verify_manifest", "service.tools:verify", contracts.VerifyManifest)
FREEZE_STATUS = _asks("freeze_status", "service.freeze:status", contracts.Nothing)
SET_FREEZE = _registry("set_freeze", "service.freeze:set_state", contracts.SetFreeze)
INCIDENT = _changes("incident", "service.incident:rollback", contracts.Incident, "network", "writes_files",
                    "writes_registry", repeatable=False)
WRITE_HANDOFF = _changes("write_handoff", "service.handoff:write", contracts.WriteHandoff, "writes_files")
PUBLISH_HANDOFF = _registry("publish_handoff", "service.handoff:publish", contracts.PublishHandoff, repeatable=False)
START_HANDOFF = _changes("start_handoff", "service.handoff:start", contracts.Nothing, "writes_files")
LIST_HANDOFFS = _reads("list_handoffs", "service.handoff:listing", contracts.Nothing)
SHOW_HANDOFF = _reads("show_handoff", "service.handoff:show", contracts.OneSnapshot)

AREA = Area(
    name="agents",
    edition="main",
    needs=("evaluation", "vault"),
    sdk="sdk:Methods",
    routes="server.routes:router",
    commands=(
        Command("improver", "improver", module="command.improver"),
        Command("task", "task", module="command.task"),
        Command("plan", "plan", module="command.plan"),
        Command("strategy", "strategy", module="command.strategy"),
        Command("lessons", "lessons", module="command.lessons"),
        Command("blackboard", "blackboard", module="command.blackboard"),
        Command("critique", "critique", module="command.critique"),
        Command("context", "context", module="command.context"),
        Command("handoff", "handoff", module="command.handoff"),
        Command("tools", "tools", module="command.tools"),
        Command("freeze", "freeze", module="command.freeze"),
        Command("incident", "incident", module="command.freeze"),
    ),
    operations=(
        REGISTER_IMPROVER, CURRENT_IMPROVER, USE_IMPROVER, LIST_IMPROVERS, SHOW_IMPROVER, IMPROVER_LINEAGE,
        PROPOSE_CHANGE, REVIEW_CHANGE, APPLY_CHANGE, SET_GATE, LIST_GATES, REMOVE_GATE, PROMOTE_IMPROVER,
        ROLLBACK_IMPROVER, PROPOSE_TASK, LIST_TASKS, SET_TASK_STATUS, CHECK_PLAN, CREATE_PLAN, SHOW_PLAN,
        ATTACH_PLAN, ADD_STRATEGY, SEARCH_STRATEGY, SHOW_STRATEGY, UPDATE_LESSONS, CURRENT_LESSONS, SEARCH_LESSONS,
        POST_CLAIM, LIST_CLAIMS, RESOLVE_CLAIM, ADD_CRITIQUE, LIST_CRITIQUES, FINISH_CRITIQUE, ADD_NOTE, LIST_NOTES,
        SEARCH_NOTES, VALIDATE_HANDOFF, COMPARE_HANDOFF, EXPORT_CONTEXT, SHOW_MANIFEST, SET_MANIFEST,
        VERIFY_MANIFEST, FREEZE_STATUS, SET_FREEZE, INCIDENT, WRITE_HANDOFF, PUBLISH_HANDOFF, START_HANDOFF,
        LIST_HANDOFFS, SHOW_HANDOFF,
    ),
)
