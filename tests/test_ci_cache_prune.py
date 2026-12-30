import datetime
import importlib.util
import json
from pathlib import Path
from typing import Any

_spec: Any = importlib.util.spec_from_file_location("ci_cache_prune", Path(__file__).resolve().parent.parent / "scripts" / "ci_cache_prune.py")
prune = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prune)

NOW = datetime.datetime(2026, 1, 20, tzinfo=datetime.timezone.utc)


def _entry(number, ref, day):
    return {"id": number, "ref": ref, "last_accessed_at": f"2026-01-{day:02d}T00:00:00Z", "size_in_bytes": 10**9}


CACHES = [_entry(1, "refs/heads/master", 19), _entry(2, "refs/heads/master", 1), _entry(3, "refs/pull/7/merge", 19),
          _entry(4, "refs/pull/8/merge", 19)]


def test_old_entries_and_those_of_closed_pull_requests_are_stale():
    assert [e["id"] for e in prune.stale(CACHES, {8}, NOW)] == [2, 3]


def test_main_deletes_them_and_a_dry_run_does_not(monkeypatch, capsys):
    calls: list = []

    def gh(*args):
        calls.append(args)
        if args[0] == "pr":
            return json.dumps([{"number": 8}])
        return "\n".join(json.dumps(e) for e in CACHES) + "\n"

    monkeypatch.setattr(prune, "gh", gh)
    prune.main(["--dry-run"])
    assert not any("DELETE" in c for c in calls) and "would delete" in capsys.readouterr().out
    prune.main([])
    assert [c[-1].rsplit("/", 1)[1] for c in calls if "DELETE" in c] == ["1", "2", "3", "4"]  # all a week old by the real clock
    assert "deleted 4 of 4 entries, 4.0 GB" in capsys.readouterr().out


def test_gh_returns_the_command_output(monkeypatch):
    monkeypatch.setattr(prune.subprocess, "run", lambda args, **kw: type("R", (), {"stdout": " ".join(args)})())
    assert prune.gh("api", "x") == "gh api x"
