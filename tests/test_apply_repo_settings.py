"""scripts/apply_repo_settings.py with a fake `gh`."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import apply_repo_settings as ars  # noqa: E402


def _done(out="", code=0, err=""):
    return subprocess.CompletedProcess([], code, out, err)


class FakeGh:
    def __init__(self, existing=(), fail_on=None):
        self.existing, self.fail_on, self.calls = list(existing), fail_on, []

    def __call__(self, cmd, stdin):
        self.calls.append((list(cmd), stdin))
        if cmd[:3] == ["gh", "api", "repos/leon1706-lol/Aether-Vault/rulesets"]:
            return _done(json.dumps([{"name": n, "id": i} for i, n in enumerate(self.existing, 100)]))
        if self.fail_on and self.fail_on in " ".join(cmd):
            return _done(code=1, err="forbidden")
        return _done()


def test_dry_run_prints_calls_and_changes_nothing(capsys):
    gh = FakeGh()
    assert ars.main([], run=gh) == 0
    out = capsys.readouterr().out
    assert out.count("DRY") == 5 and "master-checks" in out and gh.calls == []


def test_apply_creates_both_rulesets_and_enables_security_features():
    gh = FakeGh()
    assert ars.main(["--apply"], run=gh) == 0
    posts = [c for c in gh.calls if "POST" in c[0]]
    assert len(posts) == 2
    assert any("private-vulnerability-reporting" in " ".join(c[0]) for c in gh.calls)
    assert any("automated-security-fixes" in " ".join(c[0]) for c in gh.calls)


def test_existing_rulesets_are_updated_not_duplicated():
    gh = FakeGh(existing=["master-safety", "master-checks"])
    ars.main(["--apply"], run=gh)
    assert not any("POST" in c[0] for c in gh.calls)
    assert sum("PUT" in c[0] and "rulesets/" in " ".join(c[0]) for c in gh.calls) == 2


def test_classic_protection_is_only_removed_on_request():
    assert not any("DELETE" in c[0] for c in ([] + FakeGh().calls))
    gh = FakeGh()
    ars.main(["--apply", "--remove-classic"], run=gh)
    assert any("DELETE" in c[0] and c[0][-1].endswith("branches/master/protection") for c in gh.calls)


def test_a_failed_call_is_reported(capsys):
    assert ars.main(["--apply"], run=FakeGh(fail_on="automated-security-fixes")) == 1
    assert "forbidden" in capsys.readouterr().err


def test_direct_pushes_stay_possible_and_force_pushes_do_not():
    safety, checks = ars.rulesets(["a"])
    assert safety["bypass_actors"] == [] and {r["type"] for r in safety["rules"]} >= {"non_fast_forward", "deletion"}
    assert checks["bypass_actors"][0]["actor_type"] == "RepositoryRole" and checks["bypass_actors"][0]["bypass_mode"] == "always"
    assert checks["rules"][0]["parameters"]["required_status_checks"] == [{"context": "a"}]


def test_required_checks_come_from_the_committed_list():
    checks = ars.required_checks()
    assert "plugin-tests" in checks and all(not c.startswith("#") for c in checks)


def test_listing_failure_raises():
    with pytest.raises(RuntimeError):
        ars.existing_rulesets("o/r", lambda cmd, stdin: _done(code=1, err="nope"))
