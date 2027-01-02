"""What the sandbox area declares. Data only."""
from av_core.area import Area, Command, Operation

from . import contracts

_LATER = "the lifecycle graph is not built yet; it will name the kinds of this operation"


def _reads(verb: str, run: str, takes: type, *more: str) -> Operation:
    return Operation(id=f"sandbox.{verb}", run=run, takes=takes, gives=dict, effects=("reads", *more))


def _changes(verb: str, run: str, takes: type, *effects: str, **more) -> Operation:
    return Operation(id=f"sandbox.{verb}", run=run, takes=takes, gives=dict, effects=effects,
                     no_kinds_reason=_LATER, **more)


RUN_JOB = _changes("run_job", "service.jobs:run", contracts.RunJob, "runs_code", "writes_files", "network",
                   repeatable=False, cost="compute")
JOB_STATUS = _changes("job_status", "service.jobs:status", contracts.OneJob, "network", "writes_registry")
CANCEL_JOB = _changes("cancel_job", "service.jobs:cancel", contracts.OneJob, "network", "writes_registry")
JOB_LOGS = _reads("job_logs", "service.jobs:logs", contracts.OneJob)
REPLAY_ACTIONS = _changes("replay_actions", "service.replay:replay", contracts.ReplayActions, "runs_code",
                          "network", "writes_files", repeatable=False, cost="compute")
JOB_QUEUE = _reads("job_queue", "service.queues:jobs", contracts.JobQueue, "network")
RUN_QUEUE = _reads("run_queue", "service.queues:runs", contracts.RunQueue, "network")

AREA = Area(
    name="sandbox",
    edition="main",
    needs=("agents", "runs"),  # a job is judged by the improver's tool manifest and listed as a run
    sdk="sdk:Methods",
    routes="server.routes:router",
    commands=(
        Command("sandbox", "sandbox", module="command.sandbox"),
        Command("replay-actions", "replay_actions", module="command.sandbox"),
        Command("scheduler", "scheduler", module="command.scheduler"),
    ),
    operations=(RUN_JOB, JOB_STATUS, CANCEL_JOB, JOB_LOGS, REPLAY_ACTIONS, JOB_QUEUE, RUN_QUEUE),
)
