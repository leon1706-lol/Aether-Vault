"""Keeps a finished migration current. Each branch and tag (in a bucket: each file) is compared with what both sides held
after the last round, and `rules.sync` decides. What is replaced or refused is kept on a branch of its own."""
from __future__ import annotations

import contextlib
import shutil
import time
from pathlib import Path
from typing import Any

from av_engine import refs
from av_engine import ignore, importhistory, materialize, repo
from av_engine import sync as av_sync
from av_engine.client import VaultClient
from av_engine.index import Index
from av_integrations.rules.refnames import flat_names
from av_integrations.rules.sync import POLICIES, Outcome, step

from . import engine, privacy, writeback
from . import plan as plans
from .state import MigrationError, State

#: platforms that changes can be written back to
TWO_WAY = ("git", "huggingface", "storage")


def _load(repo_root: Path, commit: str | None) -> dict[str, Any] | None:
    return av_sync.load_local_commit(repo_root, commit) if commit else None


def _tree(repo_root: Path, commit: str | None) -> dict[str, Any]:
    tree: dict[str, Any] = (_load(repo_root, commit) or {}).get("tree", {})
    return tree


def _local(repo_root: Path, ref: str) -> str | None:
    path = repo_root / ".av" / ref
    return path.read_text(encoding="utf-8").strip() or None if path.is_file() else None


def _hashes(repo_root: Path, commit: str | None) -> dict[str, str]:
    return {path: entry["hash"] for path, entry in _tree(repo_root, commit).items()}


def _follows(repo_root: Path, old: str | None, new: str | None) -> bool:
    if not old or not new:
        return True
    return av_sync.is_ancestor(lambda name: _load(repo_root, name), old, new)


def _boxed(value: Any) -> tuple[str | None] | None:
    return None if value is None else (value[0],)


class _Round:
    def __init__(self, repo_root: Path, state: State, source: Any, two_way: bool, policy: str) -> None:
        self.repo_root, self.state, self.source = repo_root, state, source
        self.two_way, self.policy = two_way, policy
        self.made: list[str] = []  # merge commits of this round
        self.stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        self.platform = state.plan()["source"]["platform"]
        self.done: list[dict[str, Any]] = []
        self.refs: dict[str, str] = state.get("refs", {})
        self.bases: dict[str, str | None] = state.get("base") or {m["source"]: m["new"] for m in state.get("moves", [])}
        self.seen: dict[str, Any] = state.get("seen", {})

    def note(self, name: str, decision: str, **more: Any) -> None:
        self.done.append({"name": name, "decision": decision, **more})

    def keep(self, name: str, commit: str | None) -> str:
        """A branch of its own for a value that was replaced or refused."""
        branch = f"sync-conflict-{name.replace('/', '-')}-{self.stamp}"
        if commit:
            refs.write_ref(self.repo_root, f"refs/heads/{branch}", commit, f"sync {self.state.id}: kept")
        return branch if commit else ""

    def move(self, name: str, ref: str, old: str | None, new: str | None) -> bool:
        """Sets the local ref; files that are checked out follow, unless a local change is in the way."""
        if new is None:
            (self.repo_root / ".av" / ref).unlink(missing_ok=True)
            return True
        head = (self.repo_root / ".av" / "HEAD").read_text(encoding="utf-8").strip()
        if head == f"ref: {ref}" and (self.repo_root / ".av" / "index").is_file():
            index = Index(self.repo_root)
            ours, theirs = _tree(self.repo_root, old), _tree(self.repo_root, new)
            if index.entries:  # else nothing was ever checked out here, and only the branch moves
                blocked, keep = materialize.merge_blockers(self.repo_root, index, ours, theirs, theirs)
                if blocked:
                    self.note(name, "blocked", paths=blocked[:20])
                    return False
                client = VaultClient(*repo.resolve_remote(self.repo_root, repo.load_config(self.repo_root)))
                materialize._materialize_tree(self.repo_root, client, theirs, index, keep=keep)
        refs.write_ref(self.repo_root, ref, new, f"sync {self.state.id}")
        return True

    def same(self, name: str, there: str, here: str | None) -> None:
        """The source holds what is here already (it was sent there): the commit here stands for that state."""
        for source_id, commit in self.state.done_revisions().items():
            if commit == there and here:
                self.state.done(source_id, here)
        self.bases[name] = here

    def ref(self, name: str, there: str | None) -> None:
        ref = self.refs.get(name)
        if ref is not None and self.platform == "storage" and there:
            here = _local(self.repo_root, ref)
            if there != here and _hashes(self.repo_root, there) == _hashes(self.repo_root, here):
                self.same(name, there, here)
                return
        if ref is None:  # new in the source
            kind, short = name.split("/", 1)
            ref = f"refs/{kind}/{flat_names([short])[short]}"
            if _local(self.repo_root, ref) not in (None, there):
                ref += "-imported"
        base, here = self.bases.get(name), _local(self.repo_root, ref)
        out = step(base, here, there, _boxed(self.seen.get(name)), _follows(self.repo_root, base, there),
                   self.two_way, self.policy)
        entry: dict[str, Any] = {}
        if out.kept and out.kept[0]:
            entry["kept"] = self.keep(name, out.kept[0])
        if out.here != here:
            if out.here is None:
                entry["kept"] = self.keep(name, here)  # deleted in the source: the commits stay reachable
            if not self.move(name, ref, here, out.here):
                return
        if self.two_way and out.there != there:
            entry["sent"] = writeback.ref(self, name, there, out.there)
        self.refs[name], self.bases[name] = ref, out.base
        self.seen[name] = None if out.seen is None else [out.seen[0]]
        if out.decision != "same" or entry:
            self.note(name, out.decision, ref=ref, **entry)

    def files(self, name: str, there: str) -> bool:
        """A bucket has no history to merge, so both sides changed means: decide file by file. True when it did."""
        ref, base = self.refs[name], self.bases.get(name)
        here = _local(self.repo_root, ref)
        trees = [_tree(self.repo_root, c) for c in (base, here, there)]
        old, ours, theirs = (_hashes(self.repo_root, c) for c in (base, here, there))
        if here is None or ours == theirs or ours == old or theirs == old:
            return False
        changes: dict[str, Any] = {}
        send: dict[str, bool] = {}
        aside: dict[str, Any] = {}
        for path in sorted({*old, *ours, *theirs}):
            out: Outcome = step(old.get(path), ours.get(path), theirs.get(path), None, True, self.two_way, self.policy)
            if out.here != ours.get(path):
                changes[path] = None if out.here is None else {"__entry__": trees[2][path]}
            if self.two_way and out.there != theirs.get(path):
                send[path] = out.there is not None
            if out.decision == "conflict":
                if out.kept and out.kept[0]:
                    aside[path] = trees[1 if out.kept[0] == ours.get(path) else 2][path]
                self.note(f"{name}:{path}", "conflict", policy=self.policy)
        merged = self.commit(name, ref, here, there, changes, f"Sync {self.state.id} with the source")
        if aside:
            branch = f"sync-conflict-{name.replace('/', '-')}-{self.stamp}"
            self.commit(name, f"refs/heads/{branch}", merged, None, {p: {"__entry__": e} for p, e in aside.items()},
                        f"Sync {self.state.id}: the other side of {len(aside)} conflict(s)")
            self.note(name, "kept", kept=branch)
        if send:
            writeback.files(self, send, _tree(self.repo_root, merged), there)
        self.bases[name] = there  # what the source held: what differs here from it is this side's
        self.note(name, "merged", ref=ref, files=len(changes), sent=len(send))
        return True

    def commit(self, name: str, ref: str, parent: str | None, other: str | None, changes: dict[str, Any], message: str) -> str:
        """A commit on `parent` (and `other`) with tree entries taken over as they are."""
        source_id = f"merge-{self.stamp}-{ref}"
        parents = tuple(p for p in (parent, other) if p)
        imported = importhistory.ImportedCommit(source_id, parents, changes, repo.commit_author(repo.load_config(self.repo_root)),
                                       time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), message,
                                       {"platform": "av", "revision": source_id})
        made = importhistory.import_history(self.repo_root, [*(importhistory.ImportedCommit(p, (), {}, "", "", "", {}) for p in parents),
                                                    imported], migration_id=self.state.id,
                                   known={p: p for p in parents})[source_id]
        self.made.append(made)
        if not self.move(name, ref, _local(self.repo_root, ref), made):
            raise MigrationError("local changes are in the way of the merge; commit them first")
        return made


def sync(repo_root: Path, migration_id: str, *, two_way: bool = False, policy: str = "branch", on_secret: str = "",
         progress: engine.Progress = lambda done, total, item: None) -> dict[str, Any]:
    """One round: what is new in the source comes here, and with `two_way` what is new here goes there."""
    if policy not in POLICIES:
        raise MigrationError(f"conflicts are settled by one of {', '.join(POLICIES)}")
    state = State(repo_root, migration_id)
    if state.status != "finalised":
        raise MigrationError(f"{migration_id} is {state.status.replace('_', ' ')}; only a finished one is kept current")
    if state.get("cutover"):
        raise MigrationError(f"{migration_id} was cut over; the source is no longer read")
    if on_secret:
        if on_secret not in privacy.ACTIONS:
            raise MigrationError(f"on_secret is one of {', '.join(privacy.ACTIONS)}")
        state.put("on_secret", on_secret)
    plan = state.plan()
    platform = plan["source"]["platform"]
    if two_way and platform not in TWO_WAY:
        raise MigrationError(f"changes can be sent back to {', '.join(TWO_WAY)}, not to {platform}")
    with engine._only_runner(state):
        source = engine.open_source(plan["adapter"]["name"], plan["source"]["location"],
                                    plan["options"].get("connection", ""))
        try:
            fresh = plans.make(source, platform, plan["source"]["location"], plan["options"])
            round_ = _Round(repo_root, state, source, two_way, policy)
            before = set(state.done_revisions().values())
            tips = engine.take_new(repo_root, state, source, fresh, round_.bases, progress)
            names = sorted({*round_.bases, *tips})
            for name in names:
                there = tips.get(name)
                if platform == "storage" and there and name in round_.refs and round_.files(name, there):
                    continue
                round_.ref(name, there)
            new = [commit for commit in state.done_revisions().values() if commit not in before]
            engine.queue_for_registry(repo_root, [*new, *round_.made],
                                      [(ref, tip) for ref in round_.refs.values() if (tip := _local(repo_root, ref))])
        finally:
            source.close()
        shutil.rmtree(repo_root / ".av" / "refs" / "migrations" / state.id, ignore_errors=True)
        rounds = state.get("rounds", [])
        record = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "two_way": two_way, "policy": policy,
                  "changes": round_.done}
        state.put("rounds", [*rounds, record])
        state.put("refs", round_.refs)
        state.put("base", round_.bases)
        state.put("seen", round_.seen)
        state.log("sync", step="sync", item=str(len(round_.done)))
    return {"migration": migration_id, "round": len(rounds) + 1, **record}


def cutover(repo_root: Path, migration_id: str, *, on_secret: str = "") -> dict[str, Any]:
    """The last round and check; afterwards the source is not read again. Nothing in the source is changed."""
    last = sync(repo_root, migration_id, on_secret=on_secret)
    open_points = [c for c in last["changes"] if c["decision"] in ("conflict", "open", "blocked")]
    state = State(repo_root, migration_id)
    checked = engine.verify(repo_root, migration_id)
    plan = state.plan()
    location = plan["source"]["location"]
    pointing = _pointing(repo_root, location)
    ready = not open_points and not checked["problems"]
    if ready:
        state.put("cutover", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return {"migration": migration_id, "final": ready, "open": open_points, "problems": checked["problems"],
            "still_points_to_the_source": pointing, "next": [
                "Point your team and your CI at this repository.",
                f"Make {location} read-only, keep it until you are sure, then remove it there."]}


def _pointing(repo_root: Path, location: str, most: int = 1 << 20) -> list[str]:
    """Small text files of this folder that still name the old place."""
    wanted = {location, location.replace("\\", "/")}
    found = []
    for path in ignore.iter_working_files(repo_root):
        with contextlib.suppress(OSError, UnicodeDecodeError):
            if path.stat().st_size <= most:
                text = path.read_text(encoding="utf-8")
                if any(value in text for value in wanted):
                    found.append(path.relative_to(repo_root).as_posix())
    config = repo_root / ".git" / "config"
    if config.is_file() and any(value in config.read_text(encoding="utf-8", errors="replace") for value in wanted):
        found.append(".git/config")
    return sorted(found)
