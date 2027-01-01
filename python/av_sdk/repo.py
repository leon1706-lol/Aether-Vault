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

from typing import Any, NoReturn
import datetime as dt
import functools
import json
import os
import uuid
from pathlib import Path

from av_engine.exceptions import AetherVaultException

from .exceptions import SDKError, error_from_code


class Repo:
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
        from av_areas.runs.command.run import current_run_id

        return current_run_id(self.path)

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

    # -- runs -----------------------------------------------------------------

    def run_start(self, name: str | None = None, parent_run_id: str | None = None, *,
                  kind: str = "train", improver_id: str | None = None) -> dict:
        from av_areas.runs.command.run import _register_remote, _state_path
        from av_engine.commitpath import capture_code_pointer

        run_id = str(uuid.uuid4())
        code_pointer = capture_code_pointer(self.path)
        registered, _resp = _register_remote(
            self.path,
            {"id": run_id, "project_id": self._cfg()["project_id"], "name": name,
             "parent_run_id": parent_run_id, "code_pointer": code_pointer,
             "kind": kind, "improver_id": improver_id},
        )
        state = {"run_id": run_id, "name": name, "status": "running",
                 "parent_run_ids": [parent_run_id] if parent_run_id else [],
                 "code_pointer": code_pointer, "kind": kind, "improver_id": improver_id}
        _state_path(self.path).write_text(json.dumps(state), encoding="utf-8")
        return {"run_id": run_id, "name": name, "kind": kind,
                "registered_server_side": registered}

    def run_finish(self, *, failed: bool = False, metrics: dict | None = None) -> dict:
        from av_areas.runs.command.run import _state_path

        path = _state_path(self.path)
        if not path.exists():
            self._fail("validation", "No active run — run_start() first.")
        state = json.loads(path.read_text(encoding="utf-8"))
        run_id = state.get("run_id")

        endpoint = f"/api/runs/{run_id}/{'fail' if failed else 'complete'}"
        delivered = False
        try:
            client = self._client()
            resp = client.session.post(f"{client.server_url}{endpoint}",
                                       json={"metrics_summary": metrics or {}},
                                       timeout=30)
            delivered = resp.status_code == 200
        except Exception:
            pass
        from av_areas.runs.command.run import _publish_actions

        actions = _publish_actions(self.path, self._client(), run_id) if delivered else None
        path.unlink(missing_ok=True)
        return {"run_id": run_id,
                "status": "failed" if failed else "completed",
                "metrics_summary": metrics or {},
                "delivered_to_registry": delivered,
                "action_log_object": actions}

    # -- research workflow (V1.8.0) -------------------------------------------

    def sweep_create(self, name: str, spec: dict, *, random_k: int | None = None, seed: int = 0) -> dict:
        from av_areas.runs.service.sweeps import SweepError, create_sweep, validate_spec

        try:
            created = create_sweep(self.path, name, validate_spec(spec), random_k=random_k, seed=seed)
        except SweepError as exc:
            raise SDKError("validation", str(exc)) from None
        return {"id": created["id"], "name": name, "mode": created["mode"], "trials": len(created["trials"]), "seed": seed}

    def sweep_run(self, sweep_id: str, *, parallel: int = 1, sandbox: bool = False, dry_run: bool = False,
                  timeout: int | None = None) -> dict:
        from av_areas.runs.service.sweeps import SweepError, load_sweep, run_sweep

        try:
            return run_sweep(self.path, load_sweep(self.path, sweep_id), parallel=parallel, use_sandbox=sandbox,
                             dry_run=dry_run, timeout=timeout)
        except SweepError as exc:
            raise SDKError("validation", str(exc)) from None

    def card(self, kind: str, ref: str = "HEAD", *, out: str | None = None, commit: bool = False,
             inspect: bool = True) -> dict:
        """Model or data card for `ref`; `out` writes it, `commit=True` also commits the file."""
        from av_areas.runs.service.cards import build_card
        from av_engine.treecommit import commit_scoped_paths
        from av_engine.refs import resolve_commit

        if kind not in ("model", "data"):
            self._fail("validation", "kind must be 'model' or 'data'")
        found = resolve_commit(self.path, ref)
        if found is None:
            self._fail("validation", f"unknown ref or commit: {ref}")
        markdown, data = build_card(self.path, kind, found, inspect=inspect)
        data["markdown"] = markdown
        out = out or (f"{kind.upper()}_CARD.md" if commit else None)
        if out:
            target = (self.path / out).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(markdown, encoding="utf-8", newline="\n")
            data["path"] = str(target)
            if commit:
                rel = str(target.relative_to(self.path.resolve())).replace("\\", "/")
                data["committed"] = commit_scoped_paths(self.path, [rel], f"{kind} card for {str(found['hash'])[:12]}",
                                                        tags=(f"card:{kind}",), result_sink=lambda _result: None)
        return data

    def repro_check(self, run_id: str, *, cmd: str | None = None, rtol: float = 1e-6, atol: float = 0.0,
                    metrics: list[str] | None = None, outputs: tuple = (), timeout: int = 3600) -> dict:
        """Re-run `run_id`'s command and compare; raises SDKError(validation) with the report on mismatch."""
        from av_areas.runs.command.repro import ReproError, check_run

        try:
            return check_run(self.path, run_id, command=cmd, rtol=rtol, atol=atol,
                             metrics_csv=",".join(metrics) if metrics else None, outputs=outputs, timeout=timeout)
        except ReproError as exc:
            raise SDKError("validation", str(exc)) from None

    def quant_metrics(self, path: str | Path, *, returns_col: str, freq: str = "daily", rf: float = 0.0,
                      record: bool = False, report: str = "quant/metrics-report.json") -> dict:
        """Performance metrics of a returns file; `record=True` commits them as quant.* metrics."""
        from av_cli.domains import quant
        from av_cli.recording import record_report
        from av_engine.sci.formats import SciError

        try:
            cols = quant.read_columns(str(path))
            metrics = quant.perf_metrics(quant.column(cols, returns_col, str(path)), periods=quant.periods_per_year(freq), rf=rf)
            recorded = {f"quant.{k}": v for k, v in metrics.items() if v is not None and k != "periods_per_year"}
            data = {"file": str(path), "freq": freq, "rf": rf, "metrics": metrics, "recorded_metrics": recorded}
            if record:
                data["committed"] = record_report(self.path, dict(data), recorded, report, "quant metrics", ("quant:metrics",))
        except SciError as exc:
            raise SDKError("validation", str(exc)) from None
        return data

    def quant_backtest(self, directory: str | Path, *, equity: str | None = None, trades: str | None = None,
                       config: str | None = None, data_ref: str | None = None, name: str | None = None,
                       freq: str = "daily", rf: float = 0.0, equity_col: str = "equity") -> dict:
        """Record a finished backtest as a run + commit (see `av quant backtest`)."""
        from av_cli.domains import quant
        from av_engine.sci.formats import SciError

        try:
            return quant.run_backtest(self.path, (self.path / directory).resolve(), equity_file=equity, trades_file=trades,
                                      config_file=config, data_ref=data_ref, name=name, freq=freq, rf=rf, equity_col=equity_col)
        except SciError as exc:
            raise SDKError("validation", str(exc)) from None

    # -- context memory -------------------------------------------------------

    def context_note(self, note: str, agent: str | None = None) -> dict:
        mem_dir = self.path / ".av" / "context"
        mem_dir.mkdir(parents=True, exist_ok=True)
        entry = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(),
                 "agent": agent or os.environ.get("AV_AUTHOR", "anonymous"),
                 "run_id": self._run_id(),
                 "note": note}
        with open(mem_dir / "memory.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return {"appended": True, "entry": entry}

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

    # -- RSI surfaces (v1.3.1) ------------------------------------------
    #
    # Scope note: every WRITE operation an autonomous loop needs to act on its own
    # self-improvement cycle is here, each reusing the same plain (non-click), side-effect-
    # free DATA functions the CLI commands call -- the same single-code-path principle
    # `commit_staged()` established for the substrate.
    #
    # Deliberately NOT reused as-is: any cmd_*.py helper whose own error path calls the
    # CLI's `fail()` -- that raises a bare `SystemExit`, wrong for a library call, which
    # must raise a catchable `SDKError` instead. `freeze_set()`/`improver_review()`/the
    # internal transition inside `improver_apply()` reimplement that one step inline.
    #
    # Pure list/search/show-many endpoints are deliberately NOT mirrored here -- one GET
    # each with no decision logic, no more discoverable via the SDK than `av ... list`
    # itself; reach them via `self._client()` or the CLI instead.

    def _online_client(self):
        client = self._client()
        if not client.server_available():
            self._fail("unreachable_queued",
                       f"Registry unreachable at {client.server_url} — this RSI surface "
                       "is server-authoritative (no offline queue for this artifact type).")
        return client

    def _freeze_guard(self) -> None:
        from av_cli.cmd_freeze import project_frozen

        frozen, reason = project_frozen(self.path)
        if frozen:
            self._fail("frozen",
                       f"Project is frozen ({reason or 'no reason given'}) — promotions "
                       "and self-edits are paused. improver_rollback() and "
                       "freeze_set(False) still work.")

    def _transition_change_set(self, client, cs_id: str, new_status: str) -> dict:
        resp = client.session.post(f"{client.server_url}/api/change-sets/{cs_id}/status",
                                   json={"status": new_status})
        if resp.status_code != 200:
            self._fail("validation",
                       f"Cannot transition change set {cs_id} to {new_status!r}: {resp.text[:200]}")
        return resp.json()

    # -- improver ---------------------------------------------------------------

    def improver_register(self, *, code_paths=(), prompt_paths=(), tool_schema_paths=(),
                          parent_id: str | None = None, policy_pack_id: str | None = None,
                          sign: bool = True) -> dict:
        from av_engine import casobj
        from av_cli.cmd_improver import _hash_paths, _set_current, current_improver_id

        self._freeze_guard()
        client = self._online_client()
        parent_id = parent_id or current_improver_id(self.path)
        manifest: dict[str, Any] = {
            "kind": "improver_manifest", "manifest_version": "1.0", "parent_id": parent_id,
            "code": _hash_paths(self.path, tuple(code_paths)),
            "prompts": _hash_paths(self.path, tuple(prompt_paths)),
            "tool_schemas": _hash_paths(self.path, tuple(tool_schema_paths)),
            "policy_pack_id": policy_pack_id,
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        if sign:
            sig = casobj.sign_object(manifest, self.path)
            if sig:
                manifest["signature"] = sig
        manifest_id = casobj.write_object(self.path, manifest)
        if not client.upload_object(casobj.object_path(self.path, manifest_id), manifest_id):
            self._fail("unreachable_queued", "Failed to upload the improver manifest object.")

        new_id = str(uuid.uuid4())
        resp = client.session.post(f"{client.server_url}/api/improvers", json={
            "id": new_id, "project_id": self._cfg()["project_id"],
            "manifest_object_id": manifest_id, "parent_id": parent_id,
        })
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the improver version: {resp.text[:200]}")
        improver_id = resp.json().get("id", new_id)
        _set_current(self.path, improver_id)
        return {"id": improver_id, "manifest_object_id": manifest_id, "parent_id": parent_id,
                "signed": "signature" in manifest}

    def improver_current(self) -> str | None:
        from av_cli.cmd_improver import current_improver_id

        return current_improver_id(self.path)

    def improver_use(self, improver_id: str) -> dict:
        from av_cli.cmd_improver import _set_current

        _set_current(self.path, improver_id)
        return {"id": improver_id}

    def improver_show(self, improver_id: str) -> dict:
        from av_engine import casobj

        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/improvers/{improver_id}")
        if resp.status_code != 200:
            self._fail("validation", f"Unknown improver version: {improver_id}")
        row = resp.json()
        manifest = casobj.read_object(self.path, row["manifest_object_id"])
        if manifest is None and client.download_object(
                row["manifest_object_id"], casobj.object_path(self.path, row["manifest_object_id"])):
            manifest = casobj.read_object(self.path, row["manifest_object_id"])
        return {**row, "manifest": manifest}

    def improver_lineage(self, improver_id: str, *, depth: int = 50) -> dict:
        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/improvers/{improver_id}/lineage",
                                  params={"depth": depth})
        if resp.status_code != 200:
            self._fail("validation", f"Unknown improver version: {improver_id}")
        return resp.json()

    def improver_propose(self, diff_text: str, rationale: str, *, risk: str = "low",
                         improver_id: str | None = None) -> dict:
        from av_engine import casobj
        from av_cli.cmd_improver import current_improver_id

        self._freeze_guard()
        client = self._online_client()
        improver_id = improver_id or current_improver_id(self.path)
        doc: dict[str, Any] = {"kind": "change_set", "improver_id": improver_id, "diff": diff_text,
              "rationale": rationale, "risk": risk,
              "created_at": dt.datetime.now(dt.timezone.utc).isoformat()}
        sig = casobj.sign_object(doc, self.path)
        if sig:
            doc["signature"] = sig
        object_id = casobj.write_object(self.path, doc)
        if not client.upload_object(casobj.object_path(self.path, object_id), object_id):
            self._fail("unreachable_queued", "Failed to upload the change-set object.")
        cs_id = str(uuid.uuid4())
        resp = client.session.post(f"{client.server_url}/api/change-sets", json={
            "id": cs_id, "project_id": self._cfg()["project_id"], "improver_id": improver_id,
            "object_id": object_id, "risk": risk,
        })
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the proposal: {resp.text[:200]}")
        return {"id": resp.json().get("id", cs_id), "improver_id": improver_id,
                "risk": risk, "object_id": object_id}

    def improver_review(self, change_set_id: str, decision: str) -> dict:
        """`decision` is `"approved"`/`"rejected"` — transitions the CHANGE SET (required
        before `improver_apply()`); distinct from `review_submit()` below, which is the
        reviewer-GATE approval `improver_promote()`'s `require_review` policy checks."""
        client = self._online_client()
        return self._transition_change_set(client, change_set_id, decision)

    def improver_apply(self, change_set_id: str) -> dict:
        from av_cli.cmd_improver import (_empty_manifest_object_id, _improver_dir,
                                         _parent_manifest_object_id, _set_current,
                                         current_improver_id)

        self._freeze_guard()
        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/change-sets/{change_set_id}")
        if resp.status_code != 200:
            self._fail("validation", f"Unknown change set: {change_set_id}")
        cs = resp.json()
        if cs["status"] != "approved":
            self._fail("validation",
                       f"Change set {change_set_id} is '{cs['status']}', not 'approved' — "
                       "call improver_review(change_set_id, 'approved') first.")
        previous = current_improver_id(self.path)
        new_id = str(uuid.uuid4())
        create_resp = client.session.post(f"{client.server_url}/api/improvers", json={
            "id": new_id, "project_id": self._cfg()["project_id"],
            "manifest_object_id": _parent_manifest_object_id(client, cs.get("improver_id"))
                                  or _empty_manifest_object_id(self.path, client),
            "parent_id": cs.get("improver_id"),
        })
        if create_resp.status_code not in (200, 201):
            self._fail("validation",
                       f"Failed to mint the applied improver version: {create_resp.text[:200]}")
        new_improver_id = create_resp.json().get("id", new_id)
        self._transition_change_set(client, change_set_id, "applied")
        if previous:
            from av_engine.fsutil import atomic_write_text

            _improver_dir(self.path).mkdir(parents=True, exist_ok=True)
            atomic_write_text(_improver_dir(self.path) / "last_good", previous)
        _set_current(self.path, new_improver_id)
        return {"change_set_id": change_set_id, "new_improver_id": new_improver_id,
                "previous_improver_id": previous}

    def improver_promote(self, candidate: str | None = None, *, into_branch: str = "main",
                         force: bool = False, dry_run: bool = False) -> dict:
        from av_cli.cmd_improver import (_evaluate_improver_policy, _promoted_path,
                                         _server_promotion, current_improver_id,
                                         load_improver_policies)
        from av_engine.fsutil import atomic_write_text

        candidate = candidate or current_improver_id(self.path)
        if not candidate:
            self._fail("validation", "No candidate improver: pass one, or improver_use() first.")
        pol = load_improver_policies(self.path).get(into_branch)

        allowed, reason, deciding_rule = True, "no improver policy armed", None
        if pol and not force:
            client = self._online_client()
            allowed, reason, deciding_rule = _evaluate_improver_policy(
                self.path, client, self._cfg(), pol, candidate)
        elif force and pol:
            reason, deciding_rule = f"improver policy BYPASSED via force on '{into_branch}'", "force"

        if allowed:
            server = _server_promotion(self.path, candidate, into_branch, force, dry_run)
            if server and server.get("policy_pack_id"):
                allowed, reason, deciding_rule = server["allowed"], server["reason"], server["rule"]

        if dry_run:
            return {"dry_run": True, "decision": "allow" if allowed else "deny",
                    "rule": deciding_rule, "reason": reason}

        self._freeze_guard()
        if not allowed:
            self._fail("review_required" if deciding_rule == "require_review" else "policy_denied",
                       reason)
        atomic_write_text(_promoted_path(self.path, into_branch), candidate)
        return {"allowed": True, "reason": reason, "rule": deciding_rule,
                "into": into_branch, "candidate": candidate}

    def improver_rollback(self, target_id: str | None = None) -> dict:
        from av_cli.cmd_improver import _improver_dir, _set_current

        last_good_path = _improver_dir(self.path) / "last_good"
        target_id = target_id or (last_good_path.read_text(encoding="utf-8").strip()
                                  if last_good_path.exists() else None)
        if not target_id:
            self._fail("validation",
                       "No rollback target: pass target_id, or apply a change set first.")
        _set_current(self.path, target_id)
        return {"active_improver_id": target_id}

    # -- canaries -----------------------------------------------------------------

    def canary_run(self, name: str, *, improver_id: str | None = None) -> dict:
        from av_engine import casobj
        from av_cli.cmd_canary import _load_registry
        from av_cli.cmd_improver import current_improver_id
        from av_cli.cmd_policy import _OPS  # type: ignore[attr-defined]
        from av_engine.handoff import load_commit, resolve_head

        object_id = _load_registry(self.path).get(name)
        if not object_id:
            self._fail("validation", f"Unknown canary suite: {name} — register it via `av canary register` first.")
        suite = casobj.read_object(self.path, object_id)
        if suite is None:
            self._fail("validation", f"Canary suite object {object_id} is missing locally.")
        _, head_hash = resolve_head(self.path)
        metrics = (load_commit(self.path, head_hash) or {}).get("metrics", {}) if head_hash else {}

        results, all_passed = [], True
        for check in suite["checks"]:
            metric, op, threshold = check.get("metric"), check.get("op", "<"), check.get("threshold")
            value = metrics.get(metric)
            ok = value is not None and op in _OPS and threshold is not None and _OPS[op](value, threshold)
            all_passed = all_passed and ok
            results.append({"name": check.get("name", metric), "metric": metric, "op": op,
                            "threshold": threshold, "value": value, "passed": ok})

        improver_id = improver_id or current_improver_id(self.path)
        client = self._client()
        reported = False
        if improver_id and not getattr(client, "locked", False) and client.server_available() and client.upload_object(
                casobj.object_path(self.path, object_id), object_id):
            resp = client.session.post(f"{client.server_url}/api/canary-results", json={
                "project_id": self._cfg()["project_id"], "improver_id": improver_id,
                "suite_object_id": object_id, "passed": all_passed, "details": {"checks": results},
            })
            reported = resp.status_code in (200, 201)
        return {"name": name, "passed": all_passed, "checks": results,
                "reported": reported, "improver_id": improver_id}

    # -- freeze ---------------------------------------------------------------

    def freeze_status(self) -> dict:
        from av_cli.cmd_freeze import project_frozen

        frozen, reason = project_frozen(self.path)
        return {"frozen": frozen, "reason": reason}

    def freeze_set(self, frozen: bool, *, reason: str | None = None) -> dict:
        client = self._online_client()
        resp = client.session.post(
            f"{client.server_url}/api/freeze/{self._cfg()['project_id']}",
            json={"frozen": frozen, "reason": reason})
        if resp.status_code == 403:
            self._fail("scope_denied",
                       "Token lacks the 'admin' scope required to "
                       f"{'freeze' if frozen else 'unfreeze'} this project.")
        if resp.status_code != 200:
            self._fail("validation", f"Registry rejected the freeze request: {resp.text[:200]}")
        return resp.json()

    # -- eval registry ---------------------------------------------------------

    def eval_show(self, suite_id: str) -> dict:
        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/eval/suites/{suite_id}")
        if resp.status_code != 200:
            self._fail("validation", f"Unknown eval suite: {suite_id}")
        return resp.json()

    def eval_freeze(self, suite_id: str) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/eval/suites/{suite_id}/freeze")
        if resp.status_code == 403:
            self._fail("scope_denied", "Token lacks the 'eval:write' scope required to freeze a suite.")
        if resp.status_code != 200:
            self._fail("validation", f"Could not freeze {suite_id}: {resp.text[:200]}")
        return resp.json()

    def eval_score(self, suite_id: str, *, run_id: str | None = None,
                   score: dict | None = None) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/eval/results", json={
            "project_id": self._cfg()["project_id"], "suite_id": suite_id,
            "run_id": run_id, "score": score or {},
        })
        if resp.status_code == 403:
            self._fail("scope_denied", "Token lacks the 'scorer' scope required to record a score.")
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the score: {resp.text[:200]}")
        return resp.json()

    def eval_reveal(self, result_id: int) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/eval/results/{result_id}/reveal")
        if resp.status_code == 403:
            self._fail("scope_denied", "Token lacks the 'scorer' scope required to reveal a result.")
        if resp.status_code != 200:
            self._fail("validation", f"Could not reveal result {result_id}: {resp.text[:200]}")
        return resp.json()

    # -- budgets ----------------------------------------------------------------

    def budget_set(self, scope_ref: str, *, scope: str = "run",
                   compute_seconds_limit: float | None = None,
                   storage_bytes_limit: int | None = None, step_limit: int | None = None) -> dict:
        if compute_seconds_limit is None and storage_bytes_limit is None and step_limit is None:
            self._fail("validation", "Provide at least one of the three limit kwargs.")
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/budgets", json={
            "project_id": self._cfg()["project_id"], "scope": scope, "scope_ref": scope_ref,
            "compute_seconds_limit": compute_seconds_limit,
            "storage_bytes_limit": storage_bytes_limit, "step_limit": step_limit,
        })
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the budget: {resp.text[:200]}")
        return resp.json()

    def budget_show(self, budget_id: str) -> dict:
        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/budgets/{budget_id}")
        if resp.status_code != 200:
            self._fail("validation", f"Unknown budget: {budget_id}")
        return resp.json()

    def budget_consume(self, budget_id: str, *, compute_seconds: float = 0,
                       storage_bytes: int = 0, steps: int = 0, auto_stop: bool = False) -> dict:
        """Spend is recorded server-side FIRST either way (never lost); raises
        `BudgetExhaustedError` (exit 17) if any dimension is now over its limit, with
        `.message` naming the exceeded dimensions. `auto_stop` also stops the runs the budget covers."""
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/budgets/{budget_id}/consume", json={
            "compute_seconds": compute_seconds, "storage_bytes": storage_bytes, "steps": steps,
            **({"auto_stop": True} if auto_stop else {}),
        })
        if resp.status_code != 200:
            self._fail("validation", f"Could not record spend: {resp.text[:200]}")
        body = resp.json()
        if body["exhausted"]:
            self._fail("budget_exhausted",
                       f"Budget {budget_id} exhausted on: {', '.join(body['exceeded_dims'])} "
                       "(the spend above was still recorded).")
        return body

    # -- plans --------------------------------------------------------------------

    def plan_create(self, doc: dict) -> dict:
        from av_engine import casobj

        client = self._online_client()
        object_id = casobj.write_object(self.path, doc)
        if not client.upload_object(casobj.object_path(self.path, object_id), object_id):
            self._fail("unreachable_queued", "Failed to upload the plan object.")
        resp = client.session.post(f"{client.server_url}/api/plans",
                                   json={"project_id": self._cfg()["project_id"], "object_id": object_id})
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the plan: {resp.text[:200]}")
        return {**resp.json(), "object_id": object_id}

    def plan_attach(self, plan_id: str, run_id: str) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/runs/{run_id}/plan",
                                   json={"plan_id": plan_id})
        if resp.status_code != 200:
            self._fail("validation", f"Could not attach plan: {resp.text[:200]}")
        return resp.json()

    # -- reviewer gate + critiques ------------------------------------------------

    def review_submit(self, target_id: str, decision: str, *, target_type: str = "improver",
                      comment: str | None = None) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/reviews", json={
            "target_type": target_type, "target_id": target_id, "decision": decision,
            "comment": comment,
        })
        if resp.status_code == 403:
            self._fail("scope_denied", "Token lacks the 'review' scope.")
        if resp.status_code == 422 and "own proposer" in resp.text:
            self._fail("validation", "You proposed this — another identity must review it.")
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the review: {resp.text[:200]}")
        return resp.json()

    def critique_add(self, target_id: str, objection: str, *, target_type: str = "improver") -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/critiques",
                                   json={"target_type": target_type, "target_id": target_id,
                                         "objection": objection})
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Could not raise critique: {resp.text[:200]}")
        return resp.json()

    def critique_finalize(self, critique_id: str, action: str, *,
                          resolution: str | None = None) -> dict:
        """`action` is `"resolve"` or `"waive"` — waiving means the objection STANDS but
        is deliberately overridden (requires the `review` scope, always audited)."""
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/critiques/{critique_id}/{action}",
                                   json={"resolution": resolution})
        if resp.status_code == 403:
            self._fail("scope_denied", f"Token lacks the 'review' scope required to {action} a critique.")
        if resp.status_code == 409:
            self._fail("validation", f"Critique {critique_id} is already finalized.")
        if resp.status_code != 200:
            self._fail("validation", f"Could not {action} critique: {resp.text[:200]}")
        return resp.json()

    # -- lessons ------------------------------------------------------------------

    def lessons_update(self, doc: dict) -> dict:
        from av_engine import casobj

        client = self._online_client()
        doc = dict(doc)
        doc.setdefault("updated_at", dt.datetime.now(dt.timezone.utc).isoformat())
        object_id = casobj.write_object(self.path, doc)
        if not client.upload_object(casobj.object_path(self.path, object_id), object_id):
            self._fail("unreachable_queued", "Failed to upload the lessons object.")
        resp = client.session.post(f"{client.server_url}/api/lessons",
                                   json={"project_id": self._cfg()["project_id"], "object_id": object_id})
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the lessons update: {resp.text[:200]}")
        return {**resp.json(), "object_id": object_id}

    def lessons_show(self, *, project_id: str | None = None) -> dict | None:
        from av_engine import casobj

        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/lessons/latest",
                                  params={"project_id": project_id or self._cfg().get("project_id")})
        if resp.status_code != 200:
            return None
        row = resp.json()
        doc = casobj.read_object(self.path, row["object_id"])
        if doc is None and client.download_object(row["object_id"],
                                                  casobj.object_path(self.path, row["object_id"])):
            doc = casobj.read_object(self.path, row["object_id"])
        return {**row, "document": doc}

    # -- blackboard -----------------------------------------------------------

    def blackboard_post(self, claim: str, *, evidence: list[dict] | None = None) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/blackboard", json={
            "project_id": self._cfg()["project_id"], "claim": claim, "evidence": evidence or [],
        })
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the claim: {resp.text[:200]}")
        return resp.json()

    def blackboard_resolve(self, entry_id: str) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/blackboard/{entry_id}/resolve")
        if resp.status_code != 200:
            self._fail("validation", f"Could not resolve {entry_id}: {resp.text[:200]}")
        return resp.json()

    # -- strategy memory --------------------------------------------------------

    def strategy_add(self, technique: str, outcome: str, *, hyperparameters: dict | None = None,
                     data_mix: dict | None = None, run_ids: list[str] | None = None) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/strategy", json={
            "project_id": self._cfg()["project_id"], "technique": technique, "outcome": outcome,
            "hyperparameters": hyperparameters, "data_mix": data_mix, "run_ids": run_ids or [],
        })
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the strategy entry: {resp.text[:200]}")
        return resp.json()

    # -- causal lineage + search ------------------------------------------------

    def lineage_link(self, cause_type: str, cause_ref: str, effect_metric: str, *,
                     effect_delta: float | None = None, verified: bool = False) -> dict:
        client = self._online_client()
        resp = client.session.post(f"{client.server_url}/api/causal-links", json={
            "project_id": self._cfg()["project_id"], "cause_type": cause_type, "cause_ref": cause_ref,
            "effect_metric": effect_metric, "effect_delta": effect_delta, "verified": verified,
        })
        if resp.status_code not in (200, 201):
            self._fail("validation", f"Registry rejected the causal link: {resp.text[:200]}")
        return resp.json()

    def search_runs(self, metric: str, *, direction: str = "up", min_delta: float = 0.0,
                    project_id: str | None = None) -> list[dict]:
        client = self._online_client()
        resp = client.session.get(f"{client.server_url}/api/search/runs", params={
            "project_id": project_id or self._cfg().get("project_id"), "metric": metric,
            "direction": direction, "min_delta": min_delta,
        })
        if resp.status_code != 200:
            self._fail("validation", f"Search failed: {resp.text[:200]}")
        return resp.json().get("matches", [])

    # -- sandbox + tool manifests -------------------------------------------------

    def sandbox_run(self, command: list[str], *, driver: str, job_id: str | None = None,
                    improver_id: str | None = None, mounts=None, network: str = "none",
                    cpu_limit: float | None = None, memory_limit_mb: int | None = None,
                    gpu: bool = False, timeout_secs: int = 3600) -> dict:
        from av_cli.cmd_sandbox import _report_job
        from av_cli.sandbox.base import JobSpec, get_driver
        from av_cli.sandbox.manifest import load_manifest, verify_spec_against_manifest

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

    def tool_manifest_set(self, improver_id: str, *, writable_paths=None, network: str | None = None,
                          network_destinations=None, gpu: bool | None = None,
                          publish: bool = False) -> dict:
        from av_cli.sandbox.manifest import load_manifest, save_manifest

        manifest = dict(load_manifest(self.path, improver_id))
        if writable_paths:
            manifest["writable_paths"] = list(writable_paths)
        if network is not None:
            manifest["network"] = network
        if network_destinations:
            manifest["network_destinations"] = list(network_destinations)
        if gpu is not None:
            manifest["gpu"] = gpu
        save_manifest(self.path, improver_id, manifest)

        published_id = None
        if publish:
            from av_engine import casobj

            client = self._online_client()
            object_id = casobj.write_object(self.path, manifest)
            if not client.upload_object(casobj.object_path(self.path, object_id), object_id):
                self._fail("unreachable_queued", "Failed to upload the manifest object.")
            resp = client.session.post(f"{client.server_url}/api/tool-manifests", json={
                "project_id": self._cfg()["project_id"], "improver_id": improver_id,
                "object_id": object_id,
            })
            if resp.status_code not in (200, 201):
                self._fail("validation", f"Registry rejected the manifest: {resp.text[:200]}")
            published_id = resp.json().get("id")
        return {"improver_id": improver_id, "manifest": manifest, "published_id": published_id}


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

    for name, method in list(vars(cls).items()):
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
