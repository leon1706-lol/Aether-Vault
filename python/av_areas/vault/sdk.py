"""The vault area's methods of `av_sdk.Repo`. Each builds the request and runs the operation the command runs too."""
from __future__ import annotations

from pathlib import Path

from av_sdk.exceptions import SDKError, error_from_code

from . import area, contracts


class Methods:
    """Needs from the class it is part of: `path`, `_operate(operation, request, **hooks)`, `_in_repo(path)`,
    `_writable()` and `_client(remote=None)`."""

    def status(self) -> dict:
        return self._operate(area.STATUS, contracts.Nothing())

    # -- working tree ----------------------------------------------------------

    def rm(self, *paths: str | Path, cached: bool = False, force: bool = False) -> dict:
        """Stops tracking PATHS (and deletes them unless `cached`); the next commit records it."""
        self._writable()
        return self._operate(area.REMOVE, contracts.Remove(tuple(self._in_repo(p) for p in paths), cached, force))

    def unstage(self, *paths: str | Path) -> dict:
        self._writable()
        return self._operate(area.UNSTAGE, contracts.Unstage(tuple(self._in_repo(p) for p in paths)))

    def checkout(self, target: str, *, force: bool = False) -> dict:
        self._writable()
        return self._operate(area.CHECKOUT, contracts.Checkout(target, force), client=self._client)

    def restore(self, source: str, *paths: str | Path, force: bool = False) -> dict:
        self._writable()
        request = contracts.Restore(source, tuple(self._in_repo(p) for p in paths), force)
        return self._operate(area.RESTORE, request, client=self._client)

    def branches(self) -> list[dict]:
        return self._operate(area.LIST_BRANCHES, contracts.Nothing())["branches"]

    def branch(self, name: str) -> dict:
        self._writable()
        return self._operate(area.CREATE_BRANCH, contracts.OneName(name))

    # -- integrity ---------------------------------------------------------------

    def verify(self, *, quick: bool = False) -> dict:
        """`av fsck`: raises `integrity_failed` (with `.report`) when something is damaged or missing."""
        report = self._operate(area.CHECK_VAULT, contracts.CheckVault(quick))
        if not report["sound"]:
            error = error_from_code(
                "integrity_failed", f"{len(report['corrupt'])} damaged and {len(report['missing'])} missing item(s).")
            error.report = report  # type: ignore[attr-defined]
            raise error
        return report

    def gc_local(self, *, dry_run: bool = True, grace_seconds: float = 14 * 86400) -> dict:
        """Deletes local objects nothing refers to; `dry_run` (the default) only reports."""
        if not dry_run:
            self._writable()
        return self._operate(area.COLLECT_LOCAL, contracts.CollectLocal(grace_seconds, dry_run))

    # -- staging and commits -----------------------------------------------------

    def add(self, *paths: str | Path) -> dict:
        """Relative paths resolve against the repository, not the caller's working directory."""
        self._writable()
        return self._operate(area.ADD, contracts.Add(tuple(str(self._in_repo(p)) for p in paths)))

    def commit(
        self,
        message: str,
        *,
        tags: list[str] | tuple = (),
        metrics: dict | None = None,
        no_upload: bool = False,
    ) -> dict:
        self._writable()
        return self._operate(area.COMMIT,
                             contracts.Commit(message, tags=tuple(tags), values=metrics, no_upload=no_upload))

    # -- the registry ------------------------------------------------------------

    def push(self, remote: str | None = None, tags: bool = False) -> dict:
        """Drains the push queue and queued tags, same payload as `av push --output json`:
        `drained`, `still_queued`, `reachable` (None when nothing was pending), `tags_pushed`,
        `tags_queued`, `tag_conflicts`, `remote`. `tags=True` also queues every local tag."""
        return self._operate(area.PUSH, contracts.Push(remote=remote, all_tags=tags))

    def fetch(self, paths: list[str] | tuple = (), *, layers: list[str] | None = None,
              fetch_all: bool = False, remote: str | None = None) -> dict:
        """Downloads the objects `paths` need at HEAD into `.av/objects`, without touching
        the working tree. `layers` restricts a single layer-split path to just those named
        layers; `fetch_all=True` prefetches everything HEAD's tree references, ignoring
        `paths`. Same payload as `av fetch --output json`."""
        request = contracts.Fetch(tuple(str(self._in_repo(p)) for p in paths), tuple(layers or ()), remote, fetch_all)
        return self._operate(area.FETCH, request,
                             client=lambda: self._client(remote) if remote else self._client())

    # -- tags / show -----------------------------------------------------------

    def tag(self, name: str, rev: str = "HEAD", *, message: str | None = None, force: bool = False) -> dict:
        """Creates (or with force moves) a tag; same payload as `av tag --output json`."""
        self._writable()
        return self._operate(area.CREATE_TAG, contracts.CreateTag(name, rev, message, force))

    def tags(self, pattern: str = "*") -> list[dict]:
        return self._operate(area.LIST_TAGS, contracts.ListTags(pattern))["tags"]

    def delete_tag(self, name: str) -> dict:
        self._writable()
        return self._operate(area.DELETE_TAG, contracts.OneName(name))

    def show(self, rev: str = "HEAD") -> dict:
        """Commit header, metrics, signature status and changed files; same payload as `av show`."""
        return self._operate(area.SHOW_COMMIT, contracts.Rev(rev))

    # -- log and diff ------------------------------------------------------------

    def log(self, limit: int = 30, branch: str | None = None) -> list[dict]:
        """Machine-readable first-parent walk from the tip (newest first); empty for a branch that is not there."""
        if branch and not (self.path / ".av" / "refs" / "heads" / branch).exists():
            return []
        found = self._operate(area.LOG, contracts.Log(limit, branch))["commits"]
        return [{"hash": c["hash"], "short": c["short"], "message": c.get("message"), "author": c.get("author"),
                 "tags": c.get("tags") or [], "metrics": c.get("metrics") or {}, "parents": c.get("parents") or []}
                for c in found]

    def compare(self, a: str | None = None, b: str | None = None, paths=None) -> dict:
        """`av diff [[a] b] [-- paths]`: artifact-aware comparison of two commits (default: HEAD with its parent)."""
        return self._operate(area.DIFF, contracts.Diff(old=a, new=b, paths=tuple(paths or ())))

    def diff_semantic(self, target: str | None = None) -> dict:
        """`compare()` of one commit (default HEAD) with its parent; an unknown `target` gives an empty diff
        with `target: None`."""
        try:
            return self.compare(b=target)
        except SDKError as exc:
            if exc.code != "validation":
                raise
        from av_engine import artifactdiff, semdiff

        empty = artifactdiff.compare_trees(self.path, {}, {})
        return {**empty, "base": None, "target": None, "summary": semdiff.human_summary(empty)}
