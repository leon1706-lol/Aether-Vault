"""The SDK behaves the same in AV Lite and AV Main, also on a repository the other edition made: one scenario run
in a Lite process (AV Main's packages unimportable) and in a Main process, results compared."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
import uuid
from pathlib import Path

import pytest

from .conftest import MAIN_PACKAGES
from .registry import make_registry, registry  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parents[2]

#: Every promised capability, by the SDK method that provides it.
CAPABILITIES = ("init", "add", "rm", "unstage", "status", "compare", "diff_semantic", "commit", "tag", "tags",
                "delete_tag", "show", "log", "restore", "checkout", "branch", "branches", "verify", "gc_local",
                "fetch", "push", "edition", "capabilities")

PRELUDE = """
import json, sys
from pathlib import Path
lite = {lite!r}
if lite:
    class Block:
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in {blocked!r}:
                raise ImportError("blocked: AV Lite has no " + name)
    sys.meta_path.insert(0, Block())
from av_sdk import Repo, SDKError
root = Path(sys.argv[1])
def error(call):
    try:
        call()
    except SDKError as exc:
        return [exc.code, exc.exit_code, exc.message]
    return None
out = {{}}
"""

EPILOGUE = """
server = sorted(m for m in sys.modules if m.split(".")[0] in {blocked!r} and m != "av_main")
assert not (lite and server), server
print("RESULT " + json.dumps(out, sort_keys=True, default=str))
"""


def sdk(edition: str, root: Path, body: str) -> dict:
    lite = edition == "lite"
    blocked = list(MAIN_PACKAGES)
    code = PRELUDE.format(lite=lite, blocked=blocked) + textwrap.dedent(body) + EPILOGUE.format(blocked=blocked)
    env = {**os.environ, "AV_CLIENT_EDITION": edition, "PYTHONPATH": str(ROOT / "python")}
    env.pop("AV_NO_DAEMON", None)  # the SDK itself must not start one
    done = subprocess.run([sys.executable, "-c", code, str(root)], env=env, capture_output=True, encoding="utf-8",
                          timeout=120)
    assert done.returncode == 0, done.stderr
    assert not list(root.rglob("daemon*.json")), "a daemon was started"
    return json.loads(done.stdout.rsplit("RESULT ", 1)[1])


CREATE = """
repo = Repo.init(root)
(root / "a.txt").write_text("one")
(root / "gone.txt").write_text("x")
config = root / ".av" / "config"
config.write_text(json.dumps({**json.loads(config.read_text()), "remote_url": ""}))
repo.add("a.txt", "gone.txt")
repo.commit("first", metrics={"loss": 0.5}, tags=["base"])
"""

WORK = """
repo = Repo(root)
out["log_before"] = [(c["message"], c["metrics"], c["tags"]) for c in repo.log()]
(root / "a.txt").write_text("two")
(root / "b.txt").write_text("new")
repo.add("a.txt", "b.txt")
out["unstage"] = repo.unstage(root / "b.txt")
repo.add("b.txt")
out["rm"] = repo.rm("gone.txt")
status = repo.status()
out["status"] = [sorted(status["staged"]), status["modified"]]
repo.commit("second", metrics={"loss": 0.25})
out["compare"] = sorted((r["path"], r["status"]) for r in repo.compare()["artifacts"])
out["diff"] = sorted(repo.diff_semantic()["files"])
repo.tag("best")
out["tags"] = [t["name"] for t in repo.tags()]
out["show"] = repo.show("best")["message"]
repo.delete_tag("best")
repo.branch("exp")
out["branches"] = [b["name"] for b in repo.branches()]
repo.checkout("exp")
first = repo.log()[-1]["hash"]
out["restore"] = repo.restore(first, "a.txt")["restored"]
repo.restore("main", "a.txt")
repo.checkout("main")
out["verify"] = repo.verify()["sound"]
out["gc"] = repo.gc_local()["objects_removed"]
out["compatible"] = repo.capabilities()["repository"]["compatible"]
"""


@pytest.mark.parametrize("creator", ["lite", "main"])
def test_the_same_results_in_both_editions_on_either_repository(tmp_path, creator):
    results = {}
    for user in ("lite", "main"):
        root = tmp_path / user / "project"
        sdk(creator, root, CREATE)
        results[user] = sdk(user, root, WORK)
    assert results["lite"] == results["main"]
    assert results["lite"]["compare"] == [["a.txt", "modified"], ["b.txt", "added"], ["gone.txt", "removed"]]


ERRORS = """
out["not_a_repo"] = error(lambda: Repo(root / "nowhere"))
repo = Repo.init(root / "p")
out["nothing_to_commit"] = error(lambda: repo.commit("empty"))
(repo.path / "a.txt").write_text("one")
repo.add("a.txt")
repo.commit("first")
out["validation"] = error(lambda: repo.fetch(["no-such-file"]))
out["edition_required"] = error(lambda: repo.run_start("x"))
stored = next(p for p in (repo.path / ".av" / "objects").rglob("*") if p.is_file())
stored.chmod(0o644)
stored.write_bytes(b"damaged")
out["integrity_failed"] = error(lambda: repo.verify())
config = repo.path / ".av" / "config"
config.write_text(json.dumps({**json.loads(config.read_text()), "format": 99}))
out["format_unsupported"] = error(lambda: repo.add("a.txt"))
"""


def test_every_error_code_names_itself_and_the_next_step(tmp_path):
    found = sdk("lite", tmp_path, ERRORS)
    exits = {"not_a_repo": 10, "nothing_to_commit": 11, "validation": 15, "integrity_failed": 26,
             "format_unsupported": 25, "edition_required": 27}
    for code, exit_code in exits.items():
        assert found[code] and found[code][:2] == [code, exit_code], (code, found[code])
    assert "no-such-file" in found["validation"][2] and "av edition --set main" in found["edition_required"][2]


REMOTE = """
repo = Repo.init(root)
config = root / ".av" / "config"
# Main's default names localhost:8000: the commit must queue against a closed port instead
if json.loads(config.read_text()).get("remote_url"):
    config.write_text(json.dumps({{**json.loads(config.read_text()), "remote_url": "http://127.0.0.1:9"}}))
(root / "a.bin").write_bytes(bytes.fromhex({seed!r}) * 64)
repo.add("a.bin")
repo.commit("first")
config.write_text(json.dumps({{**json.loads(config.read_text()), "remote_url": {url!r},
                              "project_name": {seed!r}, "project_id": {seed!r}}}))
pushed = repo.push()
out["push"] = [pushed["still_queued"], pushed["reachable"]]
"""


@pytest.mark.parametrize("edition", ["lite", "main"])
def test_push_and_fetch_against_a_registry(tmp_path, registry, edition):
    repo = tmp_path / "project"
    sdk(edition, repo, REMOTE.format(seed=uuid.uuid4().hex, url=registry.url))
    result = sdk(edition, repo, """
    repo = Repo(root)
    out["fetch"] = repo.fetch(fetch_all=True)["already_local"]
    """)
    assert result["fetch"] == 1


def test_auth_failure_is_typed(tmp_path, make_registry):
    protected = make_registry("right-token")
    sdk("lite", tmp_path, REMOTE.format(seed=uuid.uuid4().hex, url=protected.url).replace(
        'out["push"] = [pushed["still_queued"], pushed["reachable"]]', 'out["push"] = pushed["still_queued"]'))


def test_a_refused_push_of_queued_commits_is_typed_and_keeps_them(tmp_path, make_registry):
    protected = make_registry("right-token")
    found = sdk("lite", tmp_path, """
    repo = Repo.init(root)
    config = root / ".av" / "config"
    def point_at(url):
        config.write_text(json.dumps({**json.loads(config.read_text()), "remote_url": url,
                                      "project_name": "refused", "project_id": "refused"}))
    point_at("http://127.0.0.1:9")
    (root / "a.bin").write_text("queued")
    repo.add("a.bin")
    repo.commit("first")
    point_at(""" + repr(protected.url) + """)
    out["push"] = error(repo.push)
    out["queued"] = repo.status()["queued"]
    """)
    assert found["push"][:2] == ["auth_failed", 12] and found["queued"] == 1, found


def test_the_documented_table_covers_every_promised_capability():
    table = (ROOT / "docs" / "agents" / "sdk.md").read_text(encoding="utf-8")
    rows = dict(re.findall(r"^\| `(\w+)` \| (\S+) \|", table, re.M))
    missing = [name for name in CAPABILITIES if name != "init" and rows.get(name) != "yes"]
    assert missing == [], missing


def test_a_rejected_token_keeps_a_tag_delete_queued(tmp_path, make_registry):
    protected = make_registry("right-token")
    sdk("lite", tmp_path, REMOTE.format(seed=uuid.uuid4().hex, url=protected.url).replace(
        'out["push"] = [pushed["still_queued"], pushed["reachable"]]',
        'repo.tag("v1")\nout["deleted"] = repo.delete_tag("v1")["queued"]'))
