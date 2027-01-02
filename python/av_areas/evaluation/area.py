"""What the evaluation area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"evaluation.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"evaluation.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


def _registry(verb: str, run: str, takes: type, **more) -> Operation:
    return _changes(verb, run, takes, "network", "writes_registry", **more)


REGISTER_SUITE = _registry("register_suite", "service.suites:register", contracts.RegisterSuite, repeatable=False)
LIST_SUITES = _reads("list_suites", "service.suites:listing", contracts.InProject, "network")
SHOW_SUITE = _reads("show_suite", "service.suites:show", contracts.OneSuite, "network")
FREEZE_SUITE = _registry("freeze_suite", "service.suites:freeze", contracts.OneSuite)
SCORE = _registry("score", "service.suites:score", contracts.ScoreSuite, repeatable=False)
RESULTS = _reads("results", "service.suites:results", contracts.ListResults, "network")
REVEAL = _registry("reveal", "service.suites:reveal", contracts.OneResult)
ADD_ADAPTER = _registry("add_adapter", "service.suites:add_adapter", contracts.AddAdapter, repeatable=False)
LIST_ADAPTERS = _reads("list_adapters", "service.suites:adapters", contracts.InProject, "network")
RUN_ADAPTER = _changes("run_adapter", "service.suites:run_adapter", contracts.RunAdapter, "network", "runs_code",
                       cost="compute")
REGISTER_CANARY = _changes("register_canary", "service.canary:register", contracts.RegisterCanary, "writes_files",
                           "writes_vault")
LIST_CANARIES = _reads("list_canaries", "service.canary:listing", contracts.Nothing)
RUN_CANARY = _registry("run_canary", "service.canary:run", contracts.RunCanary, repeatable=False)
CANARY_STATUS = _reads("canary_status", "service.canary:status", contracts.CanaryStatus, "network")
SET_POLICY = _changes("set_policy", "service.policy:set_policy", contracts.SetPolicy, "writes_files")
LIST_POLICIES = _reads("list_policies", "service.policy:listing", contracts.Nothing)
REMOVE_POLICY = _changes("remove_policy", "service.policy:remove", contracts.OnePolicy, "writes_files")
DECIDE_PROMOTION = _reads("decide_promotion", "service.policy:decide", contracts.DecidePromotion)
REPORT_DECISION = _registry("report_decision", "service.policy:report_decision", contracts.ReportDecision,
                            repeatable=False)
PUBLISH_PACK = _changes("publish_pack", "service.packs:publish", contracts.PublishPack, "network", "writes_vault",
                        "writes_registry", repeatable=False)
ROLLBACK_PACK = _registry("rollback_pack", "service.packs:rollback", contracts.Nothing, repeatable=False)
SHOW_PACK = _reads("show_pack", "service.packs:show", contracts.OnePack, "network")
PACK_LOG = _reads("pack_log", "service.packs:log", contracts.PackLog, "network")
VERIFY_PACK = _reads("verify_pack", "service.packs:verify", contracts.OnePack, "network")
SUBMIT_REVIEW = _registry("submit_review", "service.review:submit", contracts.SubmitReview, repeatable=False)
LIST_REVIEWS = _reads("list_reviews", "service.review:listing", contracts.ListReviews, "network")
SET_BUDGET = _registry("set_budget", "service.budget:set_budget", contracts.SetBudget, repeatable=False)
SHOW_BUDGET = _reads("show_budget", "service.budget:show", contracts.OneBudget, "network")
ATTACH_BUDGET = _registry("attach_budget", "service.budget:attach", contracts.AttachBudget)
SPEND_BUDGET = _registry("spend_budget", "service.budget:consume", contracts.SpendBudget, repeatable=False)
SHOW_COMPANY_RULES = _reads("show_company_rules", "service.company:show", contracts.Nothing, "network")
SET_COMPANY_RULES = _registry("set_company_rules", "service.company:set_rules", contracts.SetCompanyRules,
                              repeatable=False)
TEST_COMPANY_RULES = _reads("test_company_rules", "service.company:test_rules", contracts.TestCompanyRules, "network")
CLEAR_COMPANY_RULES = _registry("clear_company_rules", "service.company:clear", contracts.Nothing, repeatable=False)

AREA = Area(
    name="evaluation",
    edition="main",
    sdk="sdk:Methods",
    routes="server.routes:router",
    commands=(
        Command("eval", "eval_group", module="command.eval"),
        Command("canary", "canary", module="command.canary"),
        Command("policy", "policy", module="command.policy"),
        Command("promote", "promote", module="command.policy"),
        Command("review", "review", module="command.review"),
        Command("budget", "budget", module="command.budget"),
    ),
    operations=(
        REGISTER_SUITE, LIST_SUITES, SHOW_SUITE, FREEZE_SUITE, SCORE, RESULTS, REVEAL, ADD_ADAPTER, LIST_ADAPTERS,
        RUN_ADAPTER, REGISTER_CANARY, LIST_CANARIES, RUN_CANARY, CANARY_STATUS, SET_POLICY, LIST_POLICIES,
        REMOVE_POLICY, DECIDE_PROMOTION, REPORT_DECISION, PUBLISH_PACK, ROLLBACK_PACK, SHOW_PACK, PACK_LOG,
        VERIFY_PACK, SUBMIT_REVIEW, LIST_REVIEWS, SET_BUDGET, SHOW_BUDGET, ATTACH_BUDGET, SPEND_BUDGET,
        SHOW_COMPANY_RULES, SET_COMPANY_RULES, TEST_COMPANY_RULES, CLEAR_COMPANY_RULES,
    ),
)
