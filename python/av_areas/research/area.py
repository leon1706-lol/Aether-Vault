"""What the research area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _computes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    """A calculation that can also record its result, which makes it a change."""
    changes = any(effect not in ("reads", "network") for effect in effects)
    return Operation(id=f"research.{verb}", run=run, takes=takes, gives=dict, effects=effects or ("reads",),
                     no_kinds_reason=_LATER if changes else "", **more)


ISA = _computes("isa", "service.aero_ops:isa", contracts.IsaAtmosphere)
NONDIM = _computes("nondim", "service.aero_ops:nondim", contracts.FlowNumbers)
INDEX_SIMULATION = _computes("index_simulation", "service.aero_ops:index_simulation", contracts.IndexSimulation,
                             "writes_files", "writes_vault")
VALIDATE = _computes("validate", "service.physics_ops:validate", contracts.ValidateSurrogate,
                     "writes_files", "writes_vault", cost="compute")
CHECK = _computes("check", "service.physics_ops:check", contracts.CheckInvariants, "writes_files", "writes_vault")
UNCERTAINTY = _computes("uncertainty", "service.physics_ops:uncertainty", contracts.ScoreUncertainty,
                        "writes_files", "writes_vault")
LEAN = _computes("lean", "service.math_ops:lean", contracts.LeanProject, "runs_code", "writes_files", cost="compute")
EQUIVALENCE = _computes("equivalence", "service.math_ops:equivalence", contracts.Equivalence)
METRICS = _computes("metrics", "service.quant_ops:metrics", contracts.PerformanceMetrics, "writes_files", "writes_vault")
LEAKAGE = _computes("leakage", "service.quant_ops:leakage", contracts.LookAheadAudit)
CV_SPLIT = _computes("cv_split", "service.quant_ops:split", contracts.CvSplit, "writes_files", "writes_vault")
DEFLATED_SHARPE = _computes("deflated_sharpe", "service.quant_ops:deflated_sharpe", contracts.DeflatedSharpe,
                            "writes_files", "writes_vault")
BACKTEST = _computes("backtest", "service.quant_ops:backtest", contracts.RecordBacktest,
                     "writes_files", "writes_vault", "writes_registry", repeatable=False)
LINK = _computes("link", "service.lineage:link", contracts.LinkCause, "network", "writes_registry", repeatable=False)
SHOW_LINKS = _computes("show_links", "service.lineage:show", contracts.ShowLinks, "reads", "network")
SEARCH_RUNS = _computes("search_runs", "service.lineage:search_runs", contracts.SearchRuns, "reads", "network")

AREA = Area(
    name="research",
    edition="main",
    needs=("runs",),
    sdk="sdk:Methods",
    routes="server.routes:router",
    commands=(
        Command("aero", "aero", module="command.aero"),
        Command("physics", "physics", module="command.physics"),
        Command("math", "math", module="command.maths"),
        Command("quant", "quant", module="command.quant"),
        Command("lineage", "lineage", module="command.lineage"),
        Command("search", "search", module="command.lineage"),
    ),
    operations=(
        ISA, NONDIM, INDEX_SIMULATION, VALIDATE, CHECK, UNCERTAINTY, LEAN, EQUIVALENCE, METRICS, LEAKAGE, CV_SPLIT,
        DEFLATED_SHARPE, BACKTEST, LINK, SHOW_LINKS, SEARCH_RUNS,
    ),
)
