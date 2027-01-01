"""`av migrate worker`: takes the registry's migration jobs by lease and runs each with the same engine as the command
line, one project folder per target. A connection's secret lives only in this process's memory."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

from av_engine import repo
from av_engine.fsutil import module_command
from av_plugin_sdk.context import Connection
from av_integrations.rules import company as migration_policy

from ..core import http, transfer
from . import access, engine, plan as plans, sync
from .state import MigrationError, State, known

#: how long to wait when there is nothing to do
IDLE_SECONDS = 30.0


class Lost(MigrationError):
    """Another worker holds the job now, or the registry refused it."""


class Job:
    """One leased job: the heartbeat that keeps the lease, and the calls about it."""

    def __init__(self, client: Any, worker: str, leased: dict[str, Any]) -> None:
        self.client, self.worker = client, worker
        self.job, self.seconds = leased["job"], int(leased.get("lease_seconds") or 60)
        self.lost = threading.Event()
        self._done = threading.Event()
        self._progress: dict[str, Any] = {}

    def post(self, what: str, body: dict[str, Any]) -> None:
        answer = self.client.session.post(f"{self.client.server_url}/api/migration/jobs/{self.job['id']}/{what}",
                                          json={"worker": self.worker, **body}, timeout=30)
        if answer.status_code == 409:
            self.lost.set()
            raise Lost(f"job {self.job['id']} is no longer held by {self.worker}")
        answer.raise_for_status()

    def progress(self, done: int, total: int, item: str) -> None:
        self._progress = {"done": done, "total": total}
        if self.lost.is_set():
            raise Lost(f"job {self.job['id']} is no longer held by {self.worker}")

    def beat(self, folder: Path) -> None:
        """Renews the lease until the job ends; a lost lease asks the running migration to stop."""
        while not self._done.wait(max(self.seconds / 3, 0.05)):
            try:
                self.post("progress", {"progress": self._progress})
            except Lost:
                for running in _in_state(folder, "running"):
                    engine.pause(folder, running)
                return
            except Exception:  # an unreachable registry: the lease holds until it expires
                continue

    def finish(self) -> None:
        self._done.set()


def _local_path(location: str) -> Path | None:
    """The folder of this computer that `location` names; None for an address on another one."""
    if location.lower().startswith("file:"):
        return Path(url2pathname(urlsplit(location).path or location[5:]))
    if re.match(r"[A-Za-z]:(?:$|[\\/])", location):  # a drive, also where it could be read as a host name
        return Path(location)
    if "://" in location or re.match(r"[\w.-]+@[\w.-]{2,}:", location):
        return None
    path = Path(location).expanduser()
    if not location or path.is_absolute() or location.startswith((".", "~", "/", "\\")) or path.exists():
        return path
    return None


def _may_read(location: str) -> None:
    """A job comes from the registry, so it may only name folders that whoever runs the worker allowed."""
    path = _local_path(location)
    if path is None:
        return
    roots = [Path(r).resolve() for r in os.environ.get("AV_MIGRATION_LOCAL_ROOTS", "").split(os.pathsep) if r]
    found = path.resolve()
    if not any(found == root or root in found.parents for root in roots):
        raise MigrationError(f"'{location}' is a folder of the worker's computer; it takes jobs only for folders below "
                             "AV_MIGRATION_LOCAL_ROOTS")


def _project(work: Path, server: str, project_id: str) -> Path:
    """The working repository of one target project, made on first use."""

    folder = work / project_id
    if not (folder / ".av").is_dir():
        folder.mkdir(parents=True, exist_ok=True)
        repo._init_repo_structure(folder, {"remote_url": server, "project_id": project_id, "project_name": project_id})
    return folder


def _in_state(folder: Path, status: str) -> list[str]:
    return [identifier for identifier in known(folder) if State(folder, identifier).status == status]


def _moved_before(folder: Path, source: str) -> str:
    """The finished, not cut over migration of `source` in this project, or ""."""
    same = {source, str(Path(source).resolve())}
    for identifier in _in_state(folder, "finalised"):
        state = State(folder, identifier)
        if state.plan()["source"]["location"] in same and not state.get("cutover"):
            return identifier
    return ""


MOST_DIGESTS = 5000  # per job, for finding the same file in two sources


def _digests(state: State) -> dict[str, int]:
    found = {i["sha256"]: i["size"] or 0 for i in state.items() if i["transferred"] and i["sha256"]}
    return dict(sorted(found.items(), key=lambda pair: (-pair[1], pair[0]))[:MOST_DIGESTS])  # the large ones matter


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    """What the registry keeps: numbers and names, no file content and no values of secrets."""
    return {"migration": report["id"], "state": report["state"], "counts": report["counts"],
            "commits": report["commits"], "bytes": report["bytes"], "open": len(report["open"]),
            "secrets": len(report["secrets"]), "transferred": report["transferred"], "verified": report["verified"],
            "saved_bytes": report["links"]["saved_bytes"]}


def carry_out(job: Job, connection: dict[str, Any] | None, work: Path,
              rules: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    """Runs one leased job; returns `("finished" | "failed", report)`."""
    from av_engine import sync as engine_sync

    spec = job.job
    wanted = plans.flat(spec["plan"])
    _may_read(spec["source"])
    folder = _project(work, job.client.server_url, spec["target_project"])
    chosen = plans.options(**{key: wanted[key] for key in plans.OPTIONS if key in wanted and key != "connection"})
    lent, region, options = None, None, {}
    if connection:
        options = dict(connection.get("options") or {})
        region = options.get("region")
        if connection.get("url"):
            _may_read(connection["url"])
        lent = Connection(connection["name"], connection["kind"], connection.get("url") or "",
                          connection.get("secret") or "", options)
        chosen["connection"] = lent.name
    beat = threading.Thread(target=job.beat, args=(folder,), daemon=True)
    beat.start()
    try:
        with engine.lend(lent):
            made = engine.make_plan(spec["source"], wanted["adapter"], chosen)
            measured = {**wanted, "bytes": made["bytes"], "encrypted": made["encrypted"], "verify": chosen["verify"]}
            refused = migration_policy.refusals(rules, spec["source"], spec["target_project"], measured, region)
            if refused:  # the approval was given for what the plan said; this is what the source really holds
                return "failed", {"state": "refused", "error": "policy_denied: " + "; ".join(refused)}
            if type(wanted.get("retention_days")) is int:
                repo.save_config(folder, {**repo.load_config(folder), "migrate.retention_days": wanted["retention_days"]})
            before = _moved_before(folder, spec["source"])
            if before:  # a repeating job keeps the project current
                changes = sync.sync(folder, before, progress=job.progress)["changes"]
                report: dict[str, Any] = {"migration": before, "state": "finalised", "changes": len(changes),
                                          "conflicts": sum("conflict" in str(c["decision"]) for c in changes)}
            else:
                engine.prepare(folder, made)
                per_second = options.get("requests_per_second")
                http.PACE = transfer.Throttle(per_second) if per_second else None
                full = engine.run(folder, made["id"], progress=job.progress,
                                  on_secret=str(wanted.get("on_secret") or ""),
                                  workers=transfer.spare_workers(options.get("workers", 4)),
                                  rate=options.get("max_rate", 0))
                report = {**_summary(full), "digests": _digests(State(folder, made["id"]))}
                certificate = State(folder, made["id"]).folder / "certificate.json"
                if certificate.is_file():  # the registry checks its signature and keeps it
                    report["certificate"] = json.loads(certificate.read_text(encoding="utf-8"))
                listed = wanted.get("permissions")
                platform, members, note = access.listed(spec["source"], made["adapter"]["name"], lent)
                members = listed if isinstance(listed, list) else members
                report.update(platform=platform, permissions=members, permissions_note=note, owner=next(
                    (m["user"] for m in members if str(m.get("level", "")).lower() in ("owner", "admin")), ""))
        if report["state"] != "finalised":
            return "failed", report
        sent = engine_sync.push_queued(folder, remote=None, all_tags=False)
        report["queued"] = len(sent.get("still_queued") or [])
        return ("failed" if report["queued"] else "finished"), report
    finally:
        job.finish()
        beat.join(timeout=5)


def _attempt(job: Job, leased: dict[str, Any], work: Path) -> tuple[str, dict[str, Any]]:
    try:
        return carry_out(job, leased.get("connection"), work, leased.get("rules"))
    except Lost as error:
        return "lost", {"error": str(error)}
    except Exception as error:  # one bad job stays alone: it is reported and the next one is taken
        return "failed", {"error": f"{type(error).__name__}: {error}"[:2000]}


# exit codes of a job's own process once it has told the registry; 1 and 2 are Python's own
EXITS = {"finished": 0, "failed": 3, "lost": 4}


def _send(job: Job, outcome: str, report: dict[str, Any]) -> tuple[str, str]:
    """Tells the registry how the job ended. Returns the outcome, and why when the job was no longer ours."""
    if outcome == "lost":
        return outcome, str(report["error"])
    try:
        job.post("report", {"outcome": outcome, "report": report})
    except Lost as error:
        return "lost", str(error)
    return outcome, ""


def _apart(job: Job, leased: dict[str, Any], work: Path) -> tuple[str, str]:
    """The job in a process of its own, so that a crash or a full memory ends this job and not the worker."""
    asked = {"server": job.client.server_url, "worker": job.worker, "leased": leased, "work": str(work)}
    done = subprocess.run(module_command(__name__), input=json.dumps(asked).encode())  # the secret stays off disk
    for outcome, code in EXITS.items():
        if done.returncode == code:
            return outcome, "the registry gave the job to another worker" if outcome == "lost" else ""
    return _send(job, "failed", {"error": f"the job's process ended with code {done.returncode} before it reported"})


def child() -> None:
    """Carries out and reports the one job given on standard input; the token is in the environment the worker was
    started with."""
    from av_engine.client import VaultClient

    asked = json.load(sys.stdin)
    job = Job(VaultClient(asked["server"], os.environ["AV_API_TOKEN"]), asked["worker"], asked["leased"])
    raise SystemExit(EXITS[_send(job, *_attempt(job, asked["leased"], Path(asked["work"])))[0]])


def run(client: Any, work: Path, worker: str, *, once: bool = False, idle: float = IDLE_SECONDS,
        stop: Callable[[], bool] = lambda: False, say: Callable[[str], None] = lambda line: None, region: str = "",
        isolate: bool = False) -> int:
    """Takes jobs until `stop` says so (or, with `once`, until there is none). Returns how many it ran."""
    done = 0
    work.mkdir(parents=True, exist_ok=True)
    while not stop():
        asked = {"worker": worker, **({"region": region} if region else {})}
        answer = client.session.post(f"{client.server_url}/api/migration/lease", json=asked, timeout=30)
        answer.raise_for_status()
        leased = answer.json()
        if not leased.get("job"):
            if leased.get("refused"):
                say(str(leased["refused"]))
            if once:
                break
            time.sleep(idle)
            continue
        job = Job(client, worker, leased)
        say(f"{job.job['id']}: {job.job['source']} into {job.job['target_project']}")
        outcome, why = _apart(job, leased, work) if isolate else _send(job, *_attempt(job, leased, work))
        if outcome == "lost":
            say(why)
            continue
        say(f"{job.job['id']}: {outcome}")
        done += 1
    return done


if __name__ == "__main__":
    child()


def refusal(error: BaseException) -> tuple[str, str] | None:
    """The documented code and message for an answer of the registry that ended the worker, else None."""
    import requests

    if isinstance(error, requests.HTTPError):
        return "validation", f"the registry refused the worker: HTTP {getattr(error.response, 'status_code', None)}"
    if isinstance(error, requests.RequestException):
        return "unreachable_queued", "Registry unreachable."
    return None
