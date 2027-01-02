"""What the runs area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, network: bool = False) -> Operation:
    return Operation(id=f"runs.{verb}", run=run, takes=takes, gives=dict,
                     effects=("reads", "network") if network else ("reads",))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"runs.{verb}", run=run, takes=takes, gives=dict, effects=effects, no_kinds_reason=_LATER, **more)


START = _changes("start", "service.runs:start", contracts.StartRun, "writes_files", "writes_registry", repeatable=False)
FINISH = _changes("finish", "service.runs:finish", contracts.FinishRun, "writes_files", "writes_registry", repeatable=False)
LIST = _reads("list", "service.runs:listing", contracts.ListRuns, network=True)
SHOW = _reads("show", "service.runs:show", contracts.OneRun, network=True)
INTEGRITY_CHECK = _changes("integrity_check", "service.runs:integrity_check", contracts.CheckIntegrity,
                           "network", "writes_registry")
STOP = _changes("stop", "service.runs:stop", contracts.StopRun, "network", "writes_registry")
SET_BRANCH_POLICY = _changes("set_branch_policy", "service.runs:set_branch_policy", contracts.SetBranchPolicy, "writes_files")
SHOW_BRANCH_POLICY = _reads("show_branch_policy", "service.runs:show_branch_policy", contracts.Nothing)
CHECK_BRANCH_POLICY = _reads("check_branch_policy", "service.runs:check_branch_policy", contracts.OneRun, network=True)
AUTO_STOP_CHECK = _changes("auto_stop_check", "service.runs:auto_stop_check", contracts.AutoStopCheck,
                           "network", "writes_registry")

CREATE_SWEEP = _changes("create_sweep", "service.sweep_ops:create", contracts.CreateSweep, "writes_files", repeatable=False)
RUN_SWEEP = _changes("run_sweep", "service.sweep_ops:run", contracts.RunSweep, "runs_code", "writes_files",
                     "writes_registry", cost="compute")
LIST_SWEEPS = _reads("list_sweeps", "service.sweep_ops:listing", contracts.Nothing)
SHOW_SWEEP = _reads("show_sweep", "service.sweep_ops:show", contracts.OneSweep)
BEST_TRIAL = _reads("best_trial", "service.sweep_ops:best", contracts.BestTrial)

CAPTURE_REPRO = _changes("capture_repro", "service.repro:capture", contracts.CaptureRepro, "writes_files")
CHECK_REPRO = _changes("check_repro", "service.repro:check", contracts.CheckRepro, "runs_code", "writes_files",
                       cost="compute")
SNAPSHOT = _changes("snapshot", "service.env:snapshot", contracts.SnapshotEnv, "writes_files", "writes_vault")
REPLAY = _reads("replay", "service.env:replay", contracts.ReplayRecipe, network=True)
INSTALL = _changes("install", "service.env:install", contracts.InstallRecipe, "runs_code", "writes_files", "network",
                   cost="download")

COMPARE_RUNS = _reads("compare_runs", "service.reports:compare_runs", contracts.CompareRuns, network=True)
COMPARE_COMMITS = _reads("compare_commits", "service.reports:compare_commits", contracts.CompareCommits)
CARD = _changes("card", "service.reports:card", contracts.MakeCard, "writes_files", "writes_vault")
INSPECT = _reads("inspect", "service.reports:inspect", contracts.InspectFile)
CONVERT_UNITS = _reads("convert_units", "service.reports:convert_units", contracts.ConvertUnits)
CHECK_UNITS = _reads("check_units", "service.reports:check_units", contracts.CheckUnits)
STATS = _changes("stats", "service.reports:statistics", contracts.Statistics, "reads", "writes_files")

AREA = Area(
    name="runs",
    edition="main",
    sdk="sdk:Methods",
    routes="server.routes:router",
    commands=(
        Command("run", "run", module="command.run"),
        Command("sweep", "sweep", module="command.sweep"),
        Command("repro", "repro", module="command.repro"),
        Command("env", "env", module="command.env"),
        Command("replay", "replay", module="command.env"),
        Command("compare", "compare", module="command.compare"),
        Command("card", "card", module="command.card"),
        Command("inspect", "inspect_cmd", module="command.inspect"),
        Command("units", "units", module="command.units"),
        Command("stats", "stats_command", edition="lite", module="command.stats"),
    ),
    operations=(
        START, FINISH, LIST, SHOW, INTEGRITY_CHECK, STOP, SET_BRANCH_POLICY, SHOW_BRANCH_POLICY, CHECK_BRANCH_POLICY,
        AUTO_STOP_CHECK, CREATE_SWEEP, RUN_SWEEP, LIST_SWEEPS, SHOW_SWEEP, BEST_TRIAL, CAPTURE_REPRO, CHECK_REPRO,
        SNAPSHOT, REPLAY, INSTALL, COMPARE_RUNS, COMPARE_COMMITS, CARD, INSPECT, CONVERT_UNITS, CHECK_UNITS, STATS,
    ),
)
