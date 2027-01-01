"""av_sdk.Repo — internal-seam implementation (v1.2.1).

Calls the project's internal functions DIRECTLY (Index, compute_status, stage_one_file,
commit_staged, flush_pending_push, semdiff, handoff builder) instead of shelling through
the click app: no chdir, no stdout capture, no output parsing. The single-writer
invariant is preserved because commits funnel through core.commit_staged →
_finalize_commit — the exact path the CLI uses.

Return values mirror the CLI's `--output json` data payloads so agents can switch
between the two surfaces freely.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn
import functools
import importlib
import os
import uuid
from pathlib import Path

from av_areas.registry import SDK
from av_core.errors import AVError
from av_engine.exceptions import AetherVaultException

from .exceptions import SDKError, error_from_code


def _area_methods() -> type:
    """One base class of everything the areas declare for `Repo`, from the generated registry."""
    found = []
    for entry in SDK:
        module, _, name = entry.partition(":")
        found.append(getattr(importlib.import_module(module), name))
    return type("AreaMethods", tuple(found), {})


# A type checker cannot follow a base class that is put together at run time.
if TYPE_CHECKING:
    class _AreaMethods:
        """Whatever the areas declare."""

        def __getattr__(self, name: str) -> Any: ...
else:
    _AreaMethods = _area_methods()


class Repo(_AreaMethods):
    """Agent-facing handle for one Aether-Vault repository."""

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        if not (self.path / ".av").is_dir():
            raise error_from_code("not_a_repo",
                                  f"{self.path} is not an Aether-Vault repository (no .av/).")
        self._recover()

    @classmethod
    def init(cls, path: str | Path, *, compress: bool | None = None) -> "Repo":
        """Creates a repository at `path` (and the directory if needed) and opens it. No network, no services."""
        from av_engine.repo import _init_repo_structure

        root = Path(path).resolve()
        if (root / ".av").is_dir():
            raise error_from_code("validation", f"{root} is already an Aether-Vault repository.")
        root.mkdir(parents=True, exist_ok=True)
        _init_repo_structure(root, {"login_mode": "local",
                                    **({} if compress is None else {"compress": "on" if compress else "off"})})
        return cls(root)

    def _recover(self) -> None:
        from av_engine import journal

        journal.recover_on_open(self.path)

    def __enter__(self) -> "Repo":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    # -- internal helpers -----------------------------------------------------

    def _index(self):
        from av_engine.index import Index

        return Index(self.path)

    def _cfg(self) -> dict:
        from av_engine.repo import load_config

        return load_config(self.path)

    def _client(self, remote: str | None = None):
        from av_engine.client import shared_client
        from av_engine.repo import resolve_remote

        return shared_client(*resolve_remote(self.path, self._cfg(), remote=remote))

    def _run_id(self) -> str | None:
        from av_engine.commitpath import resolve_run_id

        return resolve_run_id(self.path)

    def _operate(self, operation, request):
        """Runs an area's operation for this repository; a refusal is its typed SDK error."""
        from av_core import operations
        from av_engine import editions

        context = operations.Context(caller="sdk", root=self.path, edition=editions.current())
        try:
            return operations.run(operation, request, context)
        except AVError as refusal:
            raise error_from_code(refusal.code, refusal.message) from None

    def _head(self):
        from av_engine.handoff import resolve_head

        return resolve_head(self.path)

    @staticmethod
    def _refused(exc: Exception) -> None:
        """A registry that refuses (sign-in, plan, lock, policy) reaches callers as its typed SDK error."""
        from av_engine.refusals import AuthenticationError

        code = getattr(exc, "av_code", None) or ("auth_failed" if isinstance(exc, AuthenticationError) else None)
        if code:
            raise error_from_code(code, str(exc)) from None

    @staticmethod
    def _fail(code: str, message: str) -> NoReturn:
        raise error_from_code(code, message)

    @staticmethod
    def _wrap_validation(fn):
        try:
            return fn()
        except SDKError:
            raise
        except AetherVaultException as exc:
            raise SDKError("validation", str(exc)) from None

    # -- status ---------------------------------------------------------------

    def status(self) -> dict:
        from av_engine.pending import load_pending_push
        from av_engine.status import compute_status

        idx = self._index()
        branch = self._head()[0]
        staged, modified, deleted, untracked = compute_status(self.path, idx)
        return {"branch": branch, "staged": sorted(staged), "modified": sorted(modified),
                "deleted": sorted(deleted), "untracked": sorted(untracked), "removed": sorted(idx.removed),
                "queued": len(load_pending_push(self.path))}

    # -- working tree ----------------------------------------------------------

    def rm(self, *paths: str | Path, cached: bool = False, force: bool = False) -> dict:
        """Stops tracking PATHS (and deletes them unless `cached`); the next commit records it."""
        from av_engine import worktree

        self._writable()
        removed = self._wrap_validation(
            lambda: worktree.remove_tracked(self.path, [self._in_repo(p) for p in paths], cached=cached, force=force))
        return {"removed": removed, "count": len(removed), "cached": cached}

    def unstage(self, *paths: str | Path) -> dict:
        from av_engine import worktree

        self._writable()
        unstaged, reason = self._wrap_validation(
            lambda: worktree.unstage(self.path, [self._in_repo(p) for p in paths]))
        return {"unstaged": unstaged, **({"reason": reason} if reason else {})}

    def checkout(self, target: str, *, force: bool = False) -> dict:
        from av_engine import worktree

        self._writable()
        return self._restoring(lambda: worktree.checkout(self.path, self._client(), target, force=force))

    def restore(self, source: str, *paths: str | Path, force: bool = False) -> dict:
        from av_engine import worktree

        self._writable()
        return self._restoring(
            lambda: worktree.restore(self.path, self._client(), source, [self._in_repo(p) for p in paths],
                                     force=force))

    def branches(self) -> list[dict]:
        from av_engine import worktree

        return worktree.list_branches(self.path)

    def branch(self, name: str) -> dict:
        from av_engine import worktree

        self._writable()
        return {"created": name, "at": self._wrap_validation(lambda: worktree.create_branch(self.path, name))}

    # -- integrity and edition -------------------------------------------------

    def verify(self, *, quick: bool = False) -> dict:
        """`av fsck`: raises `integrity_failed` (with `.report`) when something is damaged or missing."""
        from av_engine.repo import configured_remote
        from av_engine.integrity import check

        report = check(self.path, quick=quick, has_remote=configured_remote(self._cfg()) is not None)
        if not report["sound"]:
            error = error_from_code(
                "integrity_failed", f"{len(report['corrupt'])} damaged and {len(report['missing'])} missing item(s).")
            error.report = report  # type: ignore[attr-defined]
            raise error
        return report

    def gc_local(self, *, dry_run: bool = True, grace_seconds: float = 14 * 86400) -> dict:
        """Deletes local objects nothing refers to; `dry_run` (the default) only reports."""
        from av_engine import localgc

        if not dry_run:
            self._writable()
        return localgc.collect(self.path, grace_seconds=grace_seconds, dry_run=dry_run)

    def edition(self) -> dict:
        from av_engine import editions

        return editions.describe()

    def capabilities(self) -> dict:
        from av_engine import editions
        from av_cli.cmd_capabilities import account_layer, remote_layer, repository_layer, software_layer

        return {"edition": editions.current(), "software": software_layer(),
                "repository": repository_layer(self.path), "remote": remote_layer(self.path),
                "account": account_layer()}

    def _in_repo(self, path: str | Path) -> Path:
        """Relative paths resolve against the repository, not the caller's working directory."""
        return Path(path) if Path(path).is_absolute() else self.path / path

    def _writable(self) -> None:
        from av_engine import repoformat

        problem = repoformat.problem(self._cfg())
        if problem:
            raise error_from_code("format_unsupported", problem)

    def _restoring(self, fn):
        import click
        from av_engine.exceptions import MissingObjectError

        try:
            return fn()
        except MissingObjectError as exc:
            raise error_from_code("integrity_failed", str(exc)) from None
        except click.ClickException as exc:
            raise error_from_code("validation", exc.message) from None
        except Exception as exc:
            self._refused(exc)
            raise

    # -- add ------------------------------------------------------------------

    def add(self, *paths: str | Path) -> dict:
        from av_engine import attributes as attr_mod
        from av_engine.ignore import iter_working_files
        from av_engine.staging import stage_one_file

        self._writable()
        cfg = self._cfg()
        threshold = cfg.get("lfs_threshold_mb", 50) * 1024 * 1024
        idx = self._index()
        rules = attr_mod.load_attributes(self.path)

        files: list[Path] = []
        for p in paths:
            po = Path(p)
            if not po.is_absolute():
                # Relative paths resolve against THE REPO, not the agent's cwd —
                # the whole point of the SDK is that callers never chdir.
                po = self.path / po
            po = po.resolve()
            if po.is_file():
                files.append(po)
            elif po.is_dir():
                from av_engine.ignore import iter_working_files

                files.extend(iter_working_files(po))

        staged: list[dict] = []
        changed = False
        for fpath in files:
            rel = str(fpath.relative_to(self.path)).replace(os.sep, "/")
            if rel.endswith(".av-pointer"):
                continue
            if stage_one_file(self.path, idx, threshold, fpath, rel,
                              attr_mod.flags_for(rules, rel)):
                changed = True
                e = idx.get_entry(rel) or {}
                staged.append({"path": rel, "type": e.get("type", "file"),
                               "hash": e.get("hash"), "size": e.get("size")})
        if changed:
            idx.save()
        return {"staged": staged, "count": len(staged)}

    # -- commit ---------------------------------------------------------------

    def commit(
        self,
        message: str,
        *,
        tags: list[str] | tuple = (),
        metrics: dict | None = None,
        no_upload: bool = False,
    ) -> dict:
        from av_engine.commitpath import commit_staged

        self._writable()
        idx = self._index()
        if not idx.get_staged_entries():
            self._fail("nothing_to_commit", "Nothing staged to commit.")

        run_id = self._run_id()
        all_tags = tuple(tags)
        if run_id and f"run:{run_id}" not in all_tags:
            all_tags = all_tags + (f"run:{run_id}",)

        sink: dict = {}

        def sink_cb(result):
            sink.update(result)

        head_hash = commit_staged(
            self.path, message, tags=all_tags, metrics=metrics or {},
            run_id=run_id, defer_upload=no_upload, result_sink=sink_cb, idx=idx,
        )
        return {
            "committed": True,
            "hash": head_hash,
            "short": (head_hash or "")[:7],
            "message": message,
            "tags": list(all_tags),
            "metrics": metrics or {},
            "run_id": run_id,
            "queued": bool(sink.get("queued")) or bool(no_upload),
            "queued_reason": sink.get("queued_reason")
                             or ("upload_deferred" if no_upload else None),
            "ref_race": sink.get("ref_race"),
        }

    # -- push -----------------------------------------------------------------

    def push(self, remote: str | None = None, tags: bool = False) -> dict:
        """Drains the push queue and queued tags, same payload as `av push --output json`:
        `drained`, `still_queued`, `reachable` (None when nothing was pending), `tags_pushed`,
        `tags_queued`, `tag_conflicts`, `remote`. `tags=True` also queues every local tag."""
        from av_engine import sync

        try:
            return sync.push_queued(self.path, remote=remote, all_tags=tags)
        except Exception as exc:
            self._refused(exc)
            raise

    # -- fetch ------------------------------------------------------------------

    def fetch(self, paths: list[str] | tuple = (), *, layers: list[str] | None = None,
              fetch_all: bool = False, remote: str | None = None) -> dict:
        """Downloads the objects `paths` need at HEAD into `.av/objects`, without touching
        the working tree. `layers` restricts a single layer-split path to just those named
        layers; `fetch_all=True` prefetches everything HEAD's tree references, ignoring
        `paths`. Mirrors `av fetch`'s CLI data payload exactly (both call the same
        `av_engine.sync` primitives) -- `{"fetched": [{"path","hash","bytes"}],
        "already_local": n, "bytes": n}`.
        """
        from av_engine.materialize import resolve_head_tree
        from av_engine.exceptions import NetworkError
        from av_engine import sync

        rel_paths = []
        for p in paths:
            po = Path(p)
            if not po.is_absolute():
                po = self.path / po
            rel_paths.append(str(po.resolve().relative_to(self.path)).replace(os.sep, "/"))

        tree = resolve_head_tree(self.path)
        try:
            selected = sync.resolve_fetch_targets(
                tree, rel_paths, fetch_all=fetch_all, layer_names=list(layers or []),
            )
            client = self._client(remote) if remote else self._client()
            result = sync.download_selected_objects(self.path, client, selected)
            result["tags_received"] = sync.receive_tags(self.path, client, self._cfg())
            return result
        except NetworkError as exc:
            raise SDKError("unreachable_queued", str(exc)) from None
        except AetherVaultException as exc:
            raise SDKError("validation", str(exc)) from None
        except Exception as exc:
            self._refused(exc)
            raise

    # -- tags / show -----------------------------------------------------------

    def tag(self, name: str, rev: str = "HEAD", *, message: str | None = None, force: bool = False) -> dict:
        """Creates (or with force moves) a tag; same payload as `av tag --output json`."""
        from av_engine.tags_sync import TagProtected, create_tag

        try:
            return create_tag(self.path, name, rev, message, force, client=self._client())
        except TagProtected as exc:
            raise SDKError("policy_denied", exc.message) from None
        except AetherVaultException as exc:
            raise SDKError("validation", str(exc)) from None

    def tags(self, pattern: str = "*") -> list[dict]:
        from av_engine.tags_sync import list_tags

        return list_tags(self.path, pattern)

    def delete_tag(self, name: str) -> dict:
        from av_engine.tags_sync import delete_tag

        try:
            return delete_tag(self.path, name, client=self._client())
        except AetherVaultException as exc:
            raise SDKError("validation", str(exc)) from None

    def show(self, rev: str = "HEAD") -> dict:
        """Commit header, metrics, signature status and changed files; same payload as `av show`."""
        from av_cli.cmd_rev import show_data

        try:
            return show_data(self.path, rev)
        except AetherVaultException as exc:
            raise SDKError("validation", str(exc)) from None
        except SystemExit:
            raise SDKError("validation", f"Commit '{rev}' is not stored locally.") from None

    # -- log ------------------------------------------------------------------

    def log(self, limit: int = 30, branch: str | None = None) -> list[dict]:
        """Machine-readable first-parent walk from the tip (newest first)."""
        from av_engine.handoff import load_commit

        if branch:
            ref = self.path / ".av" / "refs" / "heads" / branch
            cur = ref.read_text().strip() if ref.exists() else None
        else:
            cur = self._head()[1]

        out: list[dict] = []
        seen: set[str] = set()
        while cur and len(out) < limit and cur not in seen:
            seen.add(cur)
            c = load_commit(self.path, cur)
            if not c:
                break
            # Local commit JSON stores a single "parents" LIST -- "parent_hash"/
            # "extra_parents" are av_server's DB *column* names, a different schema.
            parents = c.get("parents") or []
            out.append({
                "hash": cur,
                "short": cur[:7],
                "message": c.get("message"),
                "author": c.get("author"),
                "tags": c.get("tags") or [],
                "metrics": c.get("metrics") or {},
                "parents": parents,
            })
            # First-parent walk, same rule as history.py::walk_history().
            cur = parents[0] if parents else None
        return out

    # -- diff -----------------------------------------------------------------

    def compare(self, a: str | None = None, b: str | None = None, paths=None) -> dict:
        """`av diff [[a] b] [-- paths]`: artifact-aware comparison of two commits (default: HEAD with its parent)."""
        from av_cli.artifactdiff import compare_commits

        try:
            return self._wrap_validation(lambda: compare_commits(self.path, a, b, tuple(paths or ())))
        except ValueError as exc:
            raise error_from_code("validation", str(exc)) from None

    def diff_semantic(self, target: str | None = None) -> dict:
        """`compare()` of one commit (default HEAD) with its parent; an unknown `target` gives an empty diff
        with `target: None`."""
        try:
            return self.compare(b=target)
        except SDKError as exc:
            if exc.code != "validation":
                raise
        from av_engine import semdiff
        from av_cli import artifactdiff

        empty = artifactdiff.compare_trees(self.path, {}, {})
        return {**empty, "base": None, "target": None, "summary": semdiff.human_summary(empty)}

    # -- context memory -------------------------------------------------------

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
        from av_engine.staging import hash_file_safe
        from av_engine.handoff import generate_handoff

        run_id = self._run_id()
        if not run_id:
            self._fail("validation", "No active run (run_start() / AV_RUN_ID) — "
                       "publish_handoff() links the .avh to a run.")

        avh_path, _md_path = generate_handoff(self.path, update=True, agent_instructions=None)

        client = self._client()
        if not client.server_available():
            self._fail("validation", f"Registry unreachable at {client.server_url} — "
                       "could not publish.")
        avh_hash = hash_file_safe(str(avh_path))
        if not client.upload_object(avh_path, avh_hash):
            self._fail("validation", "Failed to upload the .avh object to the registry.")
        resp = client.session.post(f"{client.server_url}/api/runs/{run_id}/avh",
                                   json={"avh_object_id": avh_hash}, timeout=30)
        if resp.status_code != 200:
            self._fail("validation",
                       f"Failed to link the .avh to run {run_id}: HTTP {resp.status_code}")
        return {"run_id": run_id, "avh_object_id": avh_hash, "path": str(avh_path)}

    # -- sandbox -------------------------------------------------

    def sandbox_run(self, command: list[str], *, driver: str, job_id: str | None = None,
                    improver_id: str | None = None, mounts=None, network: str = "none",
                    cpu_limit: float | None = None, memory_limit_mb: int | None = None,
                    gpu: bool = False, timeout_secs: int = 3600) -> dict:
        from av_cli.cmd_sandbox import _report_job
        from av_cli.sandbox.base import JobSpec, get_driver
        from av_areas.agents.service.manifest import load_manifest, verify_spec_against_manifest

        from av_engine.exceptions import UnsafePathError
        from av_cli.sandbox.ids import validate_job_id

        try:
            job_id = validate_job_id(job_id or str(uuid.uuid4()))
        except UnsafePathError as exc:
            self._fail("validation", str(exc))
        spec = JobSpec(job_id=job_id, command=list(command), cwd=self.path,
                       mounts=list(mounts or []), network=network, cpu_limit=cpu_limit,
                       memory_limit_mb=memory_limit_mb, gpu=gpu, timeout_secs=timeout_secs)
        manifest = load_manifest(self.path, improver_id or "")
        ok, reason = verify_spec_against_manifest(spec, manifest)
        if not ok:
            _report_job(self.path, job_id, driver, improver_id, list(command), "failed")
            self._fail("validation", f"Tool manifest violation: {reason}")
        try:
            drv = get_driver(driver, self.path)
            status = drv.submit(spec)
        except ValueError as exc:
            self._fail("validation", str(exc))
        _report_job(self.path, job_id, driver, improver_id, list(command), status.state)
        result = {"job_id": job_id, "driver": driver, "isolation": getattr(drv, "isolation", "none"), "state": status.state,
                 "exit_code": status.exit_code, "message": status.message}
        if status.state == "failed":
            # Matches `av sandbox run`'s contract: a failed job is a failure the caller
            # must handle, not a silent success-shaped dict.
            self._fail("validation", f"Sandbox job {job_id} failed: {status.message}")
        return result

    def sandbox_status(self, job_id: str, *, driver: str) -> dict:
        from av_cli.cmd_sandbox import _report_status
        from av_cli.sandbox.base import get_driver

        try:
            status = get_driver(driver, self.path).status(job_id)
        except ValueError as exc:
            self._fail("validation", str(exc))
        _report_status(self.path, job_id, status.state, status.exit_code)
        return {"job_id": job_id, "state": status.state, "exit_code": status.exit_code,
                "message": status.message}


def _recorded(method, words: list[str]):
    """Wraps an SDK method so it appends to the agent action log, like the CLI's same-named command."""
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        from av_engine import actionlog

        code = 0
        try:
            return method(self, *args, **kwargs)
        except SDKError as exc:
            code = exc.exit_code
            raise
        except BaseException:
            code = 1
            raise
        finally:
            actionlog.record(self.path, words, "sdk", code)

    return wrapper


def _record_agent_methods(cls) -> None:
    """Every mutating RSI/agent method (`improver_register`, `budget_set`, ...) records its call; the words come from
    the method name, with SDK's singular `tool_` mapped to the CLI group `tools`."""
    from av_engine.actionlog import is_mutating

    methods = {name: method for klass in reversed(cls.__mro__[:-1]) for name, method in vars(klass).items()}
    for name, method in methods.items():
        if name.startswith("_") or not callable(method):
            continue
        words = name.split("_")
        words[0] = {"tool": "tools"}.get(words[0], words[0])
        if is_mutating(words):
            setattr(cls, name, _recorded(method, words))


_record_agent_methods(Repo)


# Methods that need AV Main: in AV Lite they raise `edition_required` with the way to install it.
MAIN_METHODS = (
    "run_start",
    "run_finish",
    "sweep_create",
    "sweep_run",
    "card",
    "repro_check",
    "quant_metrics",
    "quant_backtest",
    "context_note",
    "handoff_dict",
    "publish_handoff",
    "improver_register",
    "improver_current",
    "improver_use",
    "improver_show",
    "improver_lineage",
    "improver_propose",
    "improver_review",
    "improver_apply",
    "improver_promote",
    "improver_rollback",
    "canary_run",
    "freeze_status",
    "freeze_set",
    "eval_show",
    "eval_freeze",
    "eval_score",
    "eval_reveal",
    "budget_set",
    "budget_show",
    "budget_consume",
    "plan_create",
    "plan_attach",
    "review_submit",
    "critique_add",
    "critique_finalize",
    "lessons_update",
    "lessons_show",
    "blackboard_post",
    "blackboard_resolve",
    "strategy_add",
    "lineage_link",
    "search_runs",
    "sandbox_run",
    "sandbox_status",
    "tool_manifest_set",
)


def _needs_main(method):
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        from av_engine import editions

        if editions.is_lite():
            raise error_from_code("edition_required", editions.requirement_message(f"Repo.{method.__name__}()"))
        return method(self, *args, **kwargs)

    # `__wrapped__` marks the methods that record an agent action (`_record_agent_methods`); don't add it to others.
    if not hasattr(method, "__wrapped__"):
        del wrapper.__wrapped__
    return wrapper


for _name in MAIN_METHODS:
    setattr(Repo, _name, _needs_main(getattr(Repo, _name)))
del _name
