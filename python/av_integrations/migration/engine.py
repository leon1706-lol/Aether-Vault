"""Runs an approved plan: transfer, commit through `import_history`, verify, move the branches, record. Stopped at any
point, running it again finishes it; the source is only read."""
from __future__ import annotations

import contextlib
import datetime
import fnmatch
import hashlib
import json
import os
import shutil
import time
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from av_engine import fsutil
from av_engine import journal
from av_engine import refs
from av_engine import tags_sync
from av_engine import commitpath, importhistory, pending as engine_pending, repo, treecommit
from av_engine.fsutil import RepoLock
from av_engine.index import Index
from av_engine.integrity import commit_state, object_is_sound, ref_targets
from av_engine.objstore import _pieces, object_file
from av_plugin_sdk.base import Source
from av_plugin_sdk.context import Connection
from av_plugin_sdk.errors import AuthError, NotFound, PluginError
from av_plugin_sdk.types import FileItem, Revision

from .. import adapters
from ..plugins import PluginRefused
from ..core import limits, transfer
from ..core.http import Http
from ..rules.refnames import flat_names
from ..rules.journal import still_to_do, to_write
from . import plan as plans
from . import privacy, proof, verifier
from . import report as reports
from .runs import ADDITIVE, METRICS, TAGS, WithRuns
from .state import MigrationError, State, known

RECORD_BRANCH = "av-imports"
#: the small file that stands for one left at the source
REFERENCE = ".avref.json"
Progress = Callable[[int, int, str], None]


class Paused(Exception):
    pass


def prepare(repo_root: Path, plan: dict[str, Any]) -> State:
    """Stores the approved plan; the same plan again finds its state."""
    plans.validate(plan)
    if not (repo_root / ".av").is_dir():
        repo._init_repo_structure(repo_root)
    state = State(repo_root, plan["id"], create=True)
    if not (state.folder / "plan.json").is_file():
        state.write_json("plan.json", plan)
        state.set_status("planned")
    elif state.plan()["hash"] != plan["hash"]:
        raise MigrationError(f"{plan['id']} exists with another plan")
    return state


#: where a sign-in of each service is sent, for locations that are not web addresses
_HOSTS = {"huggingface": "huggingface.co", "wandb": "api.wandb.ai", "github": "api.github.com", "gitlab": "gitlab.com",
          "kaggle": "www.kaggle.com"}


#: adapters that send their sign-in to the host the source (or destination) address names, not the connection's
_TO_ADDRESS = frozenset({"croissant", "databricks", "mlflow", "oci", "storage"})


def _reached(location: str, name: str) -> str:
    """The host of `location` when adapter `name` will sign in there, else ""."""
    scheme = location.partition("://")[0]
    if name in _TO_ADDRESS and (scheme.startswith("http") or "+http" in scheme or scheme == "oci"):
        return urlsplit(location).hostname or ""
    return ""


#: sign-ins handed to this process for one job (the migration worker), never stored
_LENT: ContextVar[Connection | None] = ContextVar("av_lent_connection", default=None)


@contextlib.contextmanager
def lend(connection: Connection | None) -> Iterator[None]:
    """While inside, `signed_in` answers `connection`'s name with it instead of looking in the user's store."""
    token = _LENT.set(connection)
    try:
        yield
    finally:
        _LENT.reset(token)


def signed_in(connection: str, location: str = "", name: str = "") -> Connection:
    """The named `av connection` with its secret, which is only ever held in memory."""
    from av_engine import accounts_store

    lent = _LENT.get()
    if lent is not None and lent.name == connection:
        return lent

    try:
        record = accounts_store.connection(connection)
        url = record.get("url") or ""
        host = urlsplit(url).hostname or urlsplit(location if location.startswith("http") else "").hostname
        # another tool's sign-in is judged by where it will really go: a plan file must not pick the server
        secret = accounts_store.connection_secret(connection, host=_reached(location, name) or host or _HOSTS.get(name, ""))
    except accounts_store.AccountError as error:
        raise MigrationError(str(error)) from error
    options = dict(record.get("options") or {})
    if record.get("allow_private"):
        options["allow_private"] = "true"
    return Connection(connection, record["kind"], url, secret, options)


def _within_permissions(source: Source, connection: Connection) -> None:
    """A plugin from others gets a sign-in only for an address its manifest declared."""
    manifest = getattr(source, "manifest", None)
    host = urlsplit(connection.url).hostname
    if manifest and host and host not in manifest.permissions.get("network", ()):
        raise PluginRefused(f"{manifest.id} did not ask to reach {host}", reason="permission")


def open_source(name: str, location: str = "", connection: str = "") -> Source:
    """The adapter, with its runs as history and signed in with the named connection. Only the name is ever stored."""
    source = WithRuns(adapters.create(name), name)
    if connection:
        signed = signed_in(connection, location, name)
        _within_permissions(source.inner, signed)
        source.inner.connect(signed)
    return source


def make_plan(location: str, name: str = "", chosen: dict[str, Any] | None = None) -> dict[str, Any]:
    """Looks at the source and writes nothing anywhere. Without `name` the source is recognised."""
    chosen = chosen or plans.options()
    if not name:
        name, found = adapters.detect(location)
        location = found.location
    elif os.path.exists(location):
        location = str(Path(location).resolve())
    source = open_source(name, location, chosen["connection"])
    try:
        return plans.make(source, name, location, chosen)
    finally:
        source.close()


def source_for(plan: dict[str, Any]) -> Source:
    source = open_source(plan["adapter"]["name"], plan["source"]["location"], plan["options"].get("connection", ""))
    pinned = plan["adapter"].get("files")
    if pinned and plans.pinned_files(source).get("files") != pinned:
        source.close()
        name, version = plan["adapter"]["name"], plan["adapter"]["version"]
        raise PluginRefused(f"this plan was made with {name} {version}; other files are installed now",
                            reason="compatibility",
                            next_step=f"Install it again with `av plugin install {name} --version {version}`, or make a new plan.")
    source.inspect(plan["source"]["location"], plans.scope(plan["options"]))
    return source


@contextlib.contextmanager
def _only_runner(state: State) -> Iterator[None]:
    with open(state.folder / "run.lock", "a+b") as handle:
        if not fsutil._try_os_lock(handle):
            raise MigrationError(f"{state.id} is being run by another process")
        try:
            yield
        finally:
            fsutil._os_unlock(handle)


def run(repo_root: Path, migration_id: str, *, progress: Progress = lambda done, total, item: None,
        accept_failed: tuple[str, ...] = (), workers: int = 4, rate: float = 0, on_secret: str = "",
        if_source_changed: str = "pin", preview: bool = False) -> dict[str, Any]:
    """Continues the migration to its end and returns the report. With `preview` it stops before any branch or tag is
    moved and says under `waiting` what would be, as `[name in the source, ref, commit]`."""
    state = State(repo_root, migration_id)
    with _only_runner(state):
        # nobody holds the lock, so a run or a finalisation still marked as going on was cut off
        if state.status == "running" or (state.folder / "finalize.json").is_file():
            _drop_torn(repo_root, state)
        if (state.folder / "finalize.json").is_file() and state.status != "rolled_back":
            return _finalise(repo_root, state)  # stopped between the first branch moved and the record
        if state.status in ("finalised", "rolled_back"):
            raise MigrationError(f"{state.id} is {state.status.replace('_', ' ')}")
        plan = state.plan()
        source = source_for(plan)
        _check_source(state, source, plan, if_source_changed)
        (state.folder / "pause").unlink(missing_ok=True)
        if on_secret:
            if on_secret not in privacy.ACTIONS:
                raise MigrationError(f"on_secret is one of {', '.join(privacy.ACTIONS)}")
            state.put("on_secret", on_secret)
        state.put("findings", [])
        state.set_status("running")
        try:
            transfer.need_space(repo_root, plan["bytes"])
            with state.session():
                _Run(repo_root, state, source, plan, progress, workers, rate).history()
        except Paused:
            state.set_status("paused")
            return _write_report(state)
        except (PluginError, OSError) as error:
            state.set_status("paused")
            _write_report(state)
            next_step = getattr(error, "next_step", "Run `av migrate resume` when it is fixed.")
            raise MigrationError(f"{error}. What was copied is kept. {next_step}") from error
        finally:
            source.close()
        failed = [i for i in state.items() if i["state"] == "failed"
                  and not any(fnmatch.fnmatch(i["path"], pattern) for pattern in accept_failed)]
        if failed:
            state.set_status("incomplete")
            return _write_report(state)
        if preview:
            state.set_status("paused")
            return {**_write_report(state), "waiting": _moves(repo_root, state)}
        return _finalise(repo_root, state)


def _drop_torn(repo_root: Path, state: State) -> None:
    """A power cut can leave objects empty or half written. Those are removed, so that their files are copied again."""
    since = (state.folder / "plan.json").stat().st_mtime - 2
    gone = set()
    for path in (repo_root / ".av" / "objects").glob("??/*"):
        digest = path.parent.name + path.name
        if len(digest) == 64 and path.stat().st_mtime >= since and not object_is_sound(repo_root, digest, path):
            path.unlink()
            gone.add(digest)
    if not gone:
        return
    for source_id, commit_hash in state.done_revisions().items():
        found, commit = commit_state(repo_root / ".av" / "commits" / f"{commit_hash}.json")
        tree = commit["tree"] if found == "ok" and commit else {}
        for item in state.items(source_id):
            pieces = {item["sha256"], *(_pieces(tree[item["path"]]) if item["path"] in tree else ())}
            if gone & pieces:
                state.record(source_id, item["path"], "failed", reason="lost when the computer stopped; copied again",
                             size=item["size"])
    (state.folder / "finalize.json").unlink(missing_ok=True)
    state.set_status("running")


def take_new(repo_root: Path, state: State, source: Source, fresh: dict[str, Any], bases: dict[str, str | None],
             progress: Progress) -> dict[str, str]:
    """Imports what the source has gained since; returns where its branches and tags are now, as commits."""
    revisions = plans.ordered(source, fresh["options"])
    done = state.done_revisions()
    held = {commit: source_id for source_id, commit in done.items()}
    previous = held.get(bases.get("heads/main") or "", "")
    if revisions and revisions[0].id.startswith("snapshot-") and previous and revisions[0].id not in done:
        state.put("superseded", sorted({*state.get("superseded", []), previous}))
        stub = Revision(previous, time=revisions[0].time)
        revisions = [stub, Revision.from_json({**revisions[0].to_json(), "parents": [previous]})]
    state.put("findings", [])
    run = _Run(repo_root, state, source, fresh, progress, 4, 0)
    before = set(done)
    transfer.need_space(repo_root, fresh["bytes"])
    with state.session():
        try:
            run.history(revisions)
        except Paused:
            raise MigrationError("secrets were found in what is new; look at `av migrate report`, then sync again with "
                                 "--on-secret exclude|redact|import") from None
    failed = [i["path"] for i in state.items() if i["state"] == "failed" and i["revision"] not in before]
    if failed:
        raise MigrationError(f"{len(failed)} new file(s) could not be taken, for example {failed[0]}; nothing was moved")
    done = state.done_revisions()
    return {ref: done[revision.id] for revision in revisions for ref in revision.refs if revision.id in done}


def _check_source(state: State, source: Source, plan: dict[str, Any], choice: str) -> None:
    """What to do when the source is not what the plan saw: stop, keep to the plan's revisions, or take them all."""
    if choice not in ("stop", "pin", "include"):
        raise MigrationError("if_source_changed is one of stop, pin, include")
    now = plans.make(source, plan["adapter"]["name"], plan["source"]["location"], plan["options"])
    if now["hash"] == plan["hash"]:
        state.put("source_change", "")
        return
    if choice == "stop":
        raise MigrationError("the source changed since the plan was made; make a new plan with `av migrate plan`")
    if choice == "pin":
        plans.pinned(plan, plans.ordered(source, plan["options"]))  # refuses when a planned revision is gone
    state.put("source_change", choice)
    state.put("warnings", [{"code": "source-changed", "item": "", "message":
                            "the source changed after the plan was made; " + (
                                "only the planned revisions were taken" if choice == "pin"
                                else "the newer revisions were taken too")}])


def _revisions(state: State, source: Source, plan: dict[str, Any]) -> list[Revision]:
    found = plans.ordered(source, plan["options"])
    return plans.pinned(plan, found) if state.get("source_change") == "pin" else found


class _Run:
    def __init__(self, repo_root: Path, state: State, source: Source, plan: dict[str, Any], progress: Progress, workers: int,
                 rate: float) -> None:
        self.repo_root, self.state, self.source, self.plan, self.progress = repo_root, state, source, plan, progress
        self.workers, self.throttle = workers, transfer.Throttle(rate)
        self.temporary = state.folder / "files"
        self.listings: OrderedDict[str, dict[str, str]] = OrderedDict()
        self.left_out = {entry["path"]: entry["reason"] for entry in plan["left_out"]}
        self.copied = 0
        self.findings: list[dict[str, Any]] = []
        self.personal: dict[str, dict[str, int]] = {}
        self.paused = False
        self.unwanted: set[Path] = set()
        self.author = repo.commit_author(repo.load_config(repo_root))
        self.on_secret = state.get("on_secret", "stop")

    def history(self, given: list[Revision] | None = None) -> None:
        chosen = self.plan["options"]
        self.retried_before = Http.retried
        revisions = _revisions(self.state, self.source, self.plan) if given is None else given
        if given is None:
            self.state.put("tips", {ref: revision.id for revision in revisions for ref in revision.refs})
        mode = chosen["mode"]
        self.left_there = {r.id for r in revisions if mode == "reference" or (mode == "hybrid" and not r.refs)}
        done = {s: h for s, h in self.state.done_revisions().items()
                if commit_state(self.repo_root / ".av" / "commits" / f"{h}.json")[0] == "ok"}
        # a revision with a failed file is made again, and so is all that follows it
        redo = {i["revision"] for i in self.state.items() if i["state"] == "failed"}
        for revision in revisions:
            if revision.id in redo or any(parent in redo for parent in revision.parents):
                redo.add(revision.id)
                done.pop(revision.id, None)
        for source_id in redo:
            with self.state.db() as db:
                db.execute("DELETE FROM items WHERE revision=?", (source_id,))
        links = getattr(getattr(self.source, "inner", None), "links", None)
        if links:
            self.state.put("links", links())
        importhistory.import_history(self.repo_root, self._commits(revisions, done), migration_id=self.state.id,
                            result_sink=self._done, known=done)
        if self.personal:
            self.state.put("personal", {**self.state.get("personal", {}), **self.personal})
        if self.paused:  # raised only now, so that what was committed is on disk and is not copied again
            raise Paused()
        shutil.rmtree(self.temporary, ignore_errors=True)

    def _done(self, source_id: str, commit_hash: str) -> None:
        self.state.put("retries", Http.retried - self.retried_before)
        if self.plan["options"]["verify"] != "none":
            self._verify(source_id, commit_hash)
        self.state.done(source_id, commit_hash)
        self.state.end("transfer", source_id)

    def _listing(self, revision: str) -> dict[str, str]:
        if revision not in self.listings:  # a bucket's earlier state can only be had from what was written down
            stored = self.state.get(f"listing:{revision}")
            self.listings[revision] = stored or {i.path: plans.identity(i, revision) for i in self.source.files(revision)}
        self.listings.move_to_end(revision)
        while len(self.listings) > 8:
            self.listings.popitem(last=False)
        return self.listings[revision]

    def _commits(self, revisions: list[Revision], done: dict[str, str]) -> Iterator[importhistory.ImportedCommit]:
        left = set(still_to_do([r.id for r in revisions], done))
        for revision in revisions:
            if (self.state.folder / "pause").exists():
                self.paused = True
                return
            if revision.id not in left:
                yield self._commit(revision, {})
                continue
            self.state.begin("transfer", revision.id)
            try:
                changes = self._changes(revision)
            except Paused:
                self.paused = True
                return
            yield self._commit(revision, changes)

    def _changes(self, revision: Revision) -> dict[str, Any]:
        items = {item.path: item for item in self.source.files(revision.id)}
        current = {path: plans.identity(item, revision.id) for path, item in items.items()}
        self.listings[revision.id] = current
        if revision.id.startswith("snapshot-"):
            self.state.put(f"listing:{revision.id}", current)
        before = self._listing(revision.parents[0]) if revision.parents and not revision.extra.get(ADDITIVE) else {}
        unchanged = sum(item.size or 0 for path, item in items.items() if before.get(path) == current[path])
        if unchanged:  # one row per revision, so that a resumed revision is not counted twice
            self.state.put(f"unchanged:{revision.id}", unchanged)
        changes: dict[str, Any] = {name: None for path in before if path not in current and path not in self.left_out
                                   for name in (path, path + REFERENCE)}
        wanted: list[FileItem] = []
        here = revision.id in self.left_there
        for path, item in items.items():
            # an unchanged file is fetched after all when the revision before only referenced it
            fetch_now = not here and bool(revision.parents) and revision.parents[0] in self.left_there
            if path in self.left_out:
                self.state.record(revision.id, path, "unsupported", reason=self.left_out[path])
            elif item.reference or here:
                if before.get(path) != current[path]:
                    changes[path], changes[path + REFERENCE] = None, self._reference(revision, item)
            elif before.get(path) != current[path] or fetch_now:
                if path in before:
                    changes[path + REFERENCE] = None
                wanted.append(item)
        changes.update(self._copy(revision, wanted))
        return changes

    def _reference(self, revision: Revision, item: FileItem) -> importhistory.Content:
        """What is needed to fetch the file later, and to say where it was if the source is gone."""
        record = {"format": "avref/1.0", "migration": self.state.id, "revision": revision.id, "path": item.path,
                  "platform": self.plan["source"]["platform"], "location": self.plan["source"]["location"],
                  "address": item.reference, "size": item.size, "hashes": dict(item.hashes)}
        content = (json.dumps(record, indent=1, sort_keys=True) + "\n").encode()
        digest = hashlib.sha256(content).hexdigest()
        target = self.temporary / digest
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        self.state.record(revision.id, item.path, "referenced", reason="left at the source", sha256=digest,
                          size=item.size)
        return importhistory.Content(digest, lambda: target)

    def _copy(self, revision: Revision, wanted: list[FileItem]) -> dict[str, Any]:
        jobs: dict[str, transfer.Job] = {}
        holders: dict[str, list[FileItem]] = {}
        for item in wanted:
            name = plans.identity(item, revision.id)
            holders.setdefault(name, []).append(item)
            target = self.temporary / hashlib.sha256(name.encode()).hexdigest()
            scope = f"migration:{self.plan['source']['platform']}:{self.plan['source']['location']}"
            jobs.setdefault(name, transfer.Job(target, partial(self.source.open, item), item.size,
                                               dict(item.hashes), scope))
        names = {job.target: name for name, job in jobs.items()}
        changes: dict[str, Any] = {}

        def arrived(amount: int) -> None:
            self.copied += amount
            self.progress(self.copied, self.plan["bytes"], "")

        for outcome in transfer.fetch_all(jobs.values(), workers=self.workers, throttle=self.throttle, progress=arrived):
            name = names[outcome.job.target]
            checked = outcome.checked
            if not outcome.error and not checked and self.plan["options"]["verify"] == "full":
                checked = self._read_again(holders[name][0]) == outcome.sha256
                if not checked:
                    outcome.job.target.unlink(missing_ok=True)
            for item in holders[name]:
                reason = str(outcome.error.message) if outcome.error else ""
                if not reason and self.plan["options"]["verify"] == "full" and not checked:
                    reason = "two reads of the source gave different content"
                if reason:
                    self.state.record(revision.id, item.path, "failed", reason=reason, size=item.size)
                    self.state.log(reason, item=item.path, step="transfer")
                    continue
                self._accept(revision, item, outcome, checked, changes)
            # only now: several files of a revision may share one downloaded copy
            if outcome.job.target in self.unwanted:
                outcome.job.target.unlink(missing_ok=True)
        self._stop_for_secrets()
        return changes

    def _accept(self, revision: Revision, item: FileItem, outcome: transfer.Done, checked: bool,
                changes: dict[str, Any]) -> None:
        """Records a copied file, after asking what the rule for secrets says."""
        target, digest = outcome.job.target, outcome.sha256
        with open(target, "rb") as handle:
            seen = privacy.scan(item.path, handle)
        found = [f for f in seen if f.secret]
        personal = Counter(f.kind for f in seen if not f.secret)
        if personal:  # a hint for people; it stops nothing
            self.personal[item.path] = dict(personal)
        if not found:
            self.state.record(revision.id, item.path, "preserved", transferred=True, verified=checked, sha256=digest,
                              size=item.size)
            changes[item.path] = importhistory.Content(digest, lambda: target)
            return
        kinds = ", ".join(sorted({f.kind for f in found}))
        if self.on_secret != "import":  # the downloaded original must not stay behind, paused or not
            self.unwanted.add(target)
        if self.on_secret == "stop":
            self.findings += [{"path": f.path, "line": f.line, "kind": f.kind, "revision": revision.id} for f in found]
        elif self.on_secret == "exclude":
            self.state.record(revision.id, item.path, "unsupported", reason=f"left out: it holds a {kinds}", size=item.size)
            changes[item.path] = None
        elif self.on_secret == "redact":
            clean = target.with_name(target.name + ".clean")
            with open(target, "rb") as source, open(clean, "wb") as out:
                privacy.redact(source, out)
            stored = hashlib.sha256(clean.read_bytes()).hexdigest()
            self.state.record(revision.id, item.path, "converted", transferred=True, verified=checked, converted=True,
                              reason=f"blanked: {kinds} (original sha256 {digest})", sha256=stored,
                              size=clean.stat().st_size)
            changes[item.path] = importhistory.Content(stored, lambda: clean)
        else:
            self.state.record(revision.id, item.path, "preserved", transferred=True, verified=checked, sha256=digest,
                              size=item.size, reason=f"imported with a {kinds}, as asked")
            changes[item.path] = importhistory.Content(digest, lambda: target)

    def _stop_for_secrets(self) -> None:
        if self.findings:
            self.state.put("findings", self.findings)
            raise Paused()

    def _read_again(self, item: FileItem) -> str:
        with self.source.open(item) as data:
            return transfer.stream_digest(data)

    def _verify(self, source_id: str, commit_hash: str) -> None:
        """What was stored is what arrived: every object of the changed files is read back."""
        sample = self.plan["options"]["verify"] == "sample"
        tree = json.loads((self.repo_root / ".av" / "commits" / f"{commit_hash}.json").read_text(encoding="utf-8"))["tree"] \
            if (self.repo_root / ".av" / "commits" / f"{commit_hash}.json").is_file() else None
        for item in [i for i in self.state.items(source_id) if i["transferred"]]:
            if sample and not item["sha256"].startswith("0"):
                continue
            entry = None if tree is None else tree.get(item["path"])
            digest = item["sha256"] if entry is None else entry["hash"]
            path = object_file(self.repo_root, item["sha256"])
            if digest != item["sha256"] or (path.is_file() and not object_is_sound(self.repo_root, item["sha256"], path)):
                self.state.record(source_id, item["path"], "failed", reason="the stored copy differs from the source",
                                  size=item["size"])

    def _commit(self, revision: Revision, changes: dict[str, Any]) -> importhistory.ImportedCommit:
        author = self.author
        if revision.author:
            author = f"{revision.author.name} <{revision.author.email}>" if revision.author.email else revision.author.name
        extra, rest = limits.fit_metadata({k: v for k, v in revision.extra.items() if k not in (ADDITIVE, METRICS, TAGS)})
        source: dict[str, Any] = {"platform": self.plan["source"]["platform"], "revision": revision.id,
                                  "adapter": self.plan["adapter"]["name"],
                                  "adapter_version": self.plan["adapter"]["version"], "time": revision.time, "extra": extra}
        if revision.committer:
            source["committer"] = revision.committer.to_json()
        if rest and changes is not None:
            kept = self.temporary / (hashlib.sha256(revision.id.encode()).hexdigest() + ".extra")
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(json.dumps(rest, sort_keys=True, default=str).encode())
            changes = {**changes, f".av-import/{hashlib.sha256(revision.id.encode()).hexdigest()[:16]}.json": kept}
        return importhistory.ImportedCommit(
            revision.id, revision.parents, changes, author, _zoned(revision.time),
            revision.message, source,
            (*(ref[5:] for ref in revision.refs if ref.startswith("tags/")), *revision.extra.get(TAGS, ())),
            dict(revision.extra.get(METRICS, {})))


# -- finalise and record ----------------------------------------------------------------------------------------------

def _write_report(state: State) -> dict[str, Any]:
    report = reports.build(state)
    state.write_json("report.json", report)
    fsutil.atomic_write_text(state.folder / "report.md", reports.markdown(report))
    return report


def queue_for_registry(repo_root: Path, commits: list[str], refs_moved: list[tuple[str, str]]) -> None:
    """Imported history is written without being queued, so it is queued here: a registry gets the commits, the
    branches and the tags with the next push."""
    cfg = repo.load_config(repo_root)
    if not repo.configured_remote(cfg):
        return
    heads = {new: f"{cfg['project_id']}/{ref[len('refs/heads/'):]}" for ref, new in refs_moved
             if ref.startswith("refs/heads/")}
    ordered = [*commits, *(new for new in heads if new not in set(commits))]
    engine_pending.queue_pending_pushes(repo_root, [(commit, heads.get(commit)) for commit in ordered])
    for ref, new in refs_moved:
        if ref.startswith("refs/tags/"):
            tags_sync.queue_tag(repo_root, ref[len("refs/tags/"):], new, remote=repo.ORIGIN)


def _moves(repo_root: Path, state: State) -> list[list[str]]:
    """`[name in the source, ref, commit]`; a branch or tag that already holds something else is left alone."""
    plan, done = state.plan(), state.done_revisions()
    # where the refs stood when the revisions were read: the source may have gone on since
    tips = {ref: done[source_id] for ref, source_id in state.get("tips", {}).items() if source_id in done}
    present = dict(ref_targets(repo_root))
    moves = []
    for kind in ("heads", "tags"):
        names = flat_names([ref.split("/", 1)[1] for ref in tips if ref.startswith(kind + "/")])
        taken = {name[len(f"refs/{kind}/"):].lower() for name in present if name.startswith(f"refs/{kind}/")}
        for original, name in sorted(names.items()):
            target = tips[f"{kind}/{original}"]
            name = plan["options"].get("rename", {}).get(f"{kind}/{original}", name)
            candidate, number = name, 1
            while candidate.lower() in taken and present.get(f"refs/{kind}/{candidate}") != target:
                number += 1
                candidate = f"{name}-imported" if number == 2 else f"{name}-imported-{number - 1}"
            taken.add(candidate.lower())
            moves.append([f"{kind}/{original}", f"refs/{kind}/{candidate}", target])
    return moves


def _finalise(repo_root: Path, state: State) -> dict[str, Any]:
    """All branches and tags or none: the moves are written down first and applied again after a crash."""
    record_of_moves = state.folder / "finalize.json"
    state.begin("finalise")
    with RepoLock(repo_root):
        if record_of_moves.is_file():
            moves = json.loads(record_of_moves.read_text(encoding="utf-8"))
        else:
            moves = []
            state.put("applied", False)
            for name, ref, target in _moves(repo_root, state):
                path = repo_root / ".av" / ref
                old = path.read_text(encoding="utf-8").strip() if path.is_file() else None
                moves.append({"source": name, "ref": ref, "old": old, "new": target})
            fsutil.atomic_write_json(record_of_moves, moves)
        if not state.get("applied"):  # a later step failed: what happened to the branches since then stays
            held = {m["ref"]: (repo_root / ".av" / m["ref"]).read_text(encoding="utf-8").strip()
                    for m in moves if (repo_root / ".av" / m["ref"]).is_file()}
            planned = [(m["ref"], m["new"]) for m in moves if held.get(m["ref"]) in (m["old"], m["new"])]
            for ref, new in to_write(held, planned):
                refs.write_ref(repo_root, ref, new, f"migration {state.id}")
            _fill_index(repo_root, moves)
            state.put("applied", True)
    shutil.rmtree(repo_root / ".av" / "refs" / "migrations" / state.id, ignore_errors=True)
    state.put("refs", {move["source"]: move["ref"] for move in moves})
    state.put("moves", moves)
    queue_for_registry(repo_root, list(state.done_revisions().values()), [(m["ref"], m["new"]) for m in moves])
    state.set_status("finalised")
    source = source_for(state.plan())
    try:
        _check_meaning(repo_root, state, source)  # first: the certificate states what it found
        proof.certify(repo_root, state, signer=repo.commit_author(repo.load_config(repo_root)),
                      fallback=_reader(source))
    finally:
        source.close()
    report = _write_report(state)
    _keep_record(repo_root, state)
    record_of_moves.unlink()
    state.end("finalise")
    return report


def _check_meaning(repo_root: Path, state: State, source: Source) -> dict[str, Any]:
    """Runs keep what they said; files that are byte for byte the source's need no second answer."""
    held = getattr(source, "inner", source)  # a project of several systems keeps its own list of runs
    recorder = held if hasattr(held, "recorded") else source
    runs = recorder.recorded() if hasattr(recorder, "recorded") else []
    found = verifier.meaning(repo_root, state.done_revisions(), runs)
    state.put("meaning", found)
    return found


def _reader(source: Source) -> verifier.Reader:
    """The file of a revision through the adapter, for sources that offer no second way to read them."""
    listed: dict[str, dict[str, FileItem]] = {}

    def read(revision: str, path: str) -> Any:
        if revision not in listed:
            listed.clear()  # asked revision by revision
            listed[revision] = {item.path: item for item in source.files(revision)}
        item = listed[revision].get(path)
        return source.open(item) if item else None

    return read


def _readable(state: State) -> list[dict[str, Any]]:
    """The items the source can still be asked about; a bucket's earlier states were checked when they were copied."""
    gone = set(state.get("superseded", []))
    return [i for i in state.items() if i["revision"] not in gone]


def references(repo_root: Path, migration_id: str) -> dict[str, Any]:
    """Asks the source again for every file that was only referenced: what is left there, and can it still be had?"""
    state = State(repo_root, migration_id)
    wanted = sorted((i["revision"], i["path"]) for i in state.items() if i["state"] == "referenced")
    missing: list[dict[str, str]] = []
    source = source_for(state.plan())
    listed: dict[str, FileItem] = {}
    held = ""
    try:
        for revision, path in wanted:
            try:
                if revision != held:
                    held, listed = revision, {}
                    listed = {item.path: item for item in source.files(revision)}
                if path not in listed:
                    raise NotFound("the source no longer lists it")
                if not listed[path].reference:  # an address outside the source is only reported
                    with source.open(listed[path]) as data:
                        data.read(1)
            except AuthError as error:
                missing.append({"path": path, "revision": revision, "why": "no permission", "detail": error.message})
            except NotFound as error:
                missing.append({"path": path, "revision": revision, "why": "gone", "detail": error.message})
            except (PluginError, OSError) as error:
                missing.append({"path": path, "revision": revision, "why": "not available now", "detail": str(error)})
    finally:
        source.close()
    return {"total": len(wanted), "available": len(wanted) - len(missing), "missing": missing}


def verify(repo_root: Path, migration_id: str, *, against_source: bool = False) -> dict[str, Any]:
    """Checks a finished migration again; with `against_source`, also whether the source would give the same plan."""
    state = State(repo_root, migration_id)
    if state.status != "finalised":
        raise MigrationError(f"{migration_id} is {state.status.replace('_', ' ')}; only a finished one can be checked")
    plan = state.plan()
    source = source_for(plan)
    try:
        result = verifier.check(repo_root, state.done_revisions(), _readable(state), plan["source"]["platform"],
                                plan["source"]["location"], _reader(source))
        result["meaning"] = _check_meaning(repo_root, state, source)
        result["problems"] = result["problems"] + result["meaning"]["problems"]
        if against_source:
            again = plans.make(source, plan["adapter"]["name"], plan["source"]["location"], plan["options"])
            result["source_unchanged"] = again["hash"] == plan["hash"]
    finally:
        source.close()
    return result


def _zoned(time: str) -> str:
    """The commit's time. A source's time without a zone is UTC (Sacred writes them so), a bare date is its midnight,
    and one that cannot be read becomes the epoch; `imported_from.time` keeps what the source wrote."""
    if len(time) == 10:
        time += "T00:00:00"
    try:
        zone = datetime.datetime.fromisoformat(time.replace("Z", "+00:00")).tzinfo
    except ValueError:
        return "1970-01-01T00:00:00+00:00"
    return time if zone else time + "+00:00"


def _fill_index(repo_root: Path, moves: list[dict[str, Any]]) -> None:
    """A project that was imported into its own, new repository: its files are known to be there already."""
    head = (repo_root / ".av" / "HEAD").read_text(encoding="utf-8").strip()
    for move in moves:
        if head == f"ref: {move['ref']}" and not move["old"] and not Index(repo_root).entries:
            tree = json.loads((repo_root / ".av" / "commits" / f"{move['new']}.json").read_text(encoding="utf-8"))["tree"]
            # into another folder nothing was written; an index there would read as "everything was deleted"
            if any((repo_root / rel).is_file() for rel in tree):
                index_tree(repo_root, tree)


def index_tree(repo_root: Path, tree: dict[str, Any]) -> None:
    """Notes `tree` as what is tracked, without touching a file."""
    fsutil.atomic_write_json_compact(repo_root / ".av" / "index", {"entries": {
        rel: {"hash": info["hash"], "size": info.get("size", 0), "mtime_ns": 0, "type": info.get("type", "artifact"),
              "staged": False, "pointer": rel + ".av-pointer" if info.get("type") == "artifact" else None,
              **{k: info[k] for k in ("layers", "chunks", "blocks") if info.get(k)}}
        for rel, info in tree.items()}})


def _keep_record(repo_root: Path, state: State) -> None:
    """Plan, report and the source-to-commit table travel with the repository, on the branch `av-imports`."""
    mapping = state.folder / "mapping.jsonl"
    fsutil.atomic_write_text(mapping, "".join(json.dumps({"source": s, "commit": c}, sort_keys=True) + "\n"
                                              for s, c in sorted(state.done_revisions().items())))
    tip = repo_root / ".av" / "refs" / "heads" / RECORD_BRANCH
    before = tip.read_text(encoding="utf-8").strip() if tip.is_file() else None
    changes = {f"{state.id}/{name}": state.folder / name
               for name in ("plan.json", "report.json", "mapping.jsonl", "certificate.json")}
    with contextlib.suppress(commitpath.NothingChangedError):
        state.put("record", {"before": before, "after": treecommit.commit_tree_changes(
            repo_root, base=before, branch=RECORD_BRANCH, changes=changes, message=f"Migration {state.id}")})
    journal.checkpoint(repo_root)  # av 1.15 would replay this commit of another branch into its index


def hydrate(repo_root: Path, within: str = "") -> dict[str, Any]:
    """Copies the files that were only referenced, below `within`, into the working tree. Where they come from is taken
    from this computer's own record of the migration, never from the reference file, which anyone can commit."""
    base = (repo_root / within).resolve()
    if not base.is_relative_to(repo_root.resolve()):
        raise MigrationError(f"{within} is outside the repository")
    found = [base] if base.is_file() else sorted(p for p in base.rglob("*" + REFERENCE) if ".av" not in p.parts)
    sources: dict[str, tuple[Source, dict[str, dict[str, FileItem]]]] = {}
    fetched: list[str] = []
    problems: list[dict[str, str]] = []
    try:
        for reference in found:
            name = reference.relative_to(repo_root.resolve()).as_posix()
            try:
                record = json.loads(reference.read_text(encoding="utf-8"))
                migration_id, revision, path = str(record["migration"]), str(record["revision"]), str(record["path"])
                if migration_id not in sources:
                    sources[migration_id] = (source_for(State(repo_root, migration_id).plan()), {})
                source, listed = sources[migration_id]
                if revision not in listed:
                    listed[revision] = {item.path: item for item in source.files(revision)}
                item = listed[revision].get(path)
                if item is None or item.reference:
                    raise MigrationError(f"{record.get('address') or path} cannot be fetched from "
                                         f"{record.get('location')}; it stays a reference")
                target = reference.with_name(reference.name[:-len(REFERENCE)])
                if target.exists():
                    raise MigrationError(f"{target.name} is there already")
                transfer.fetch(transfer.Job(target, partial(source.open, item), item.size, dict(item.hashes)))
                reference.unlink()
                fetched.append(name[:-len(REFERENCE)])
            except (PluginError, MigrationError, OSError, ValueError, KeyError) as error:
                problems.append({"item": name, "reason": str(error)})
    finally:
        for source, _listed in sources.values():
            source.close()
    return {"fetched": fetched, "problems": problems, "found": len(found)}


# -- control -----------------------------------------------------------------------------------------------------------

def pause(repo_root: Path, migration_id: str) -> None:
    state = State(repo_root, migration_id)
    if state.status != "running":
        raise MigrationError(f"{migration_id} is not running")
    (state.folder / "pause").touch()


def cancel(repo_root: Path, migration_id: str) -> None:
    state = State(repo_root, migration_id)
    with _only_runner(state):
        if state.status == "finalised":
            raise MigrationError(f"{migration_id} is finished; `av migrate rollback` takes it back")
        _remove_commits(repo_root, state)
        shutil.rmtree(state.folder / "files", ignore_errors=True)
        state.set_status("cancelled")


def rollback(repo_root: Path, migration_id: str) -> dict[str, Any]:
    """Puts branches and tags back and removes the commits. Their objects go with the next `av gc --local`."""
    state = State(repo_root, migration_id)
    with _only_runner(state), RepoLock(repo_root):
        if state.status != "finalised":
            raise MigrationError(f"{migration_id} is not finished; `av migrate cancel` removes it")
        moves = state.get("moves", [])
        record = state.get("record")
        if record:
            moves = moves + [{"ref": f"refs/heads/{RECORD_BRANCH}", "old": record["before"], "new": record["after"]}]
        for move in moves:
            path = repo_root / ".av" / move["ref"]
            if path.is_file() and path.read_text(encoding="utf-8").strip() not in (move["new"], move["old"] or ""):
                raise MigrationError(f"{move['ref']} moved since the migration; reset it yourself before rolling back")
        state.begin("rollback")
        journal.checkpoint(repo_root)
        for move in moves:
            path = repo_root / ".av" / move["ref"]
            if move["old"] is None:
                path.unlink(missing_ok=True)
            else:
                refs.write_ref(repo_root, move["ref"], move["old"], f"rollback {migration_id}")
        _remove_commits(repo_root, state, extra=[record["after"]] if record else [])
        if state.get("moves"):
            _empty_index_of(repo_root, state.get("moves"))
        state.set_status("rolled_back")
        state.end("rollback")
    return _write_report(state)


def _empty_index_of(repo_root: Path, moves: list[dict[str, Any]]) -> None:
    head = (repo_root / ".av" / "HEAD").read_text(encoding="utf-8").strip()
    if any(head == f"ref: {move['ref']}" and not move["old"] for move in moves):
        ref = repo_root / ".av" / head[5:]
        fsutil.atomic_write_text(ref, "")
        fsutil.atomic_write_json_compact(repo_root / ".av" / "index", {"entries": {}})


def _remove_commits(repo_root: Path, state: State, extra: list[str] | None = None) -> None:
    """Deletes what this migration added and no other branch or tag leads to."""
    added = set(importhistory.imported_commits(repo_root, state.id)) | set(extra or [])
    pending = [target for name, target in ref_targets(repo_root) if not name.startswith(f"refs/migrations/{state.id}/")]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        state_of, commit = commit_state(repo_root / ".av" / "commits" / f"{current}.json")
        if commit:
            pending += commit.get("parents") or []
    for commit_hash in added - seen:
        (repo_root / ".av" / "commits" / f"{commit_hash}.json").unlink(missing_ok=True)
    shutil.rmtree(repo_root / ".av" / "refs" / "migrations" / state.id, ignore_errors=True)


#: days a finished migration keeps its log and temporary files (`migrate.retention_days` in `.av/config`)
RETENTION_DAYS = 30


def tidy(repo_root: Path) -> list[str]:
    """Removes the log and temporary files of migrations that ended long ago; plan, report and manifest stay."""
    days = repo.load_config(repo_root).get("migrate.retention_days", RETENTION_DAYS)
    limit = time.time() - float(days) * 86400
    removed = []
    for migration_id in known(repo_root):
        state = State(repo_root, migration_id)
        log = state.folder / "log.ndjson"
        if state.status in ("finalised", "rolled_back", "cancelled") and log.is_file() and log.stat().st_mtime < limit:
            log.unlink()
            shutil.rmtree(state.folder / "files", ignore_errors=True)
            removed.append(migration_id)
    return removed


def history(repo_root: Path) -> list[dict[str, Any]]:
    tidy(repo_root)
    result = []
    for migration_id in known(repo_root):
        state = State(repo_root, migration_id)
        plan = state.plan()
        result.append({"id": migration_id, "state": state.status, "source": plan["source"], "revisions": plan["revisions"],
                       "bytes": plan["bytes"], "retries": state.get("retries", 0), **state.progress()})
    return result
