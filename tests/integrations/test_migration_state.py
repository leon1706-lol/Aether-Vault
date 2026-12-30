import pytest

from av_integrations.migration import state as states
from av_integrations.migration.state import MigrationError, State

MIG = "mig_0123abcd"


def test_what_is_kept_of_a_migration(tmp_path):
    (tmp_path / ".av").mkdir()
    assert states.known(tmp_path) == []
    with pytest.raises(MigrationError, match="not a migration id"):
        State(tmp_path, "../x")
    with pytest.raises(MigrationError, match="no migration"):
        State(tmp_path, MIG)
    made = State(tmp_path, MIG, create=True)
    made.write_json("plan.json", {"b": 2, "a": 1})
    assert made.plan() == {"a": 1, "b": 2} and states.known(tmp_path) == [MIG]
    assert made.status == "planned" and made.get("refs", {}) == {}
    made.set_status("running")
    with pytest.raises(ValueError):
        made.set_status("odd")
    made.put("refs", {"heads/main": "refs/heads/main"})
    assert State(tmp_path, MIG).get("refs") == {"heads/main": "refs/heads/main"}
    made.record("r1", "a", "failed", reason="x", size=3)
    made.record("r1", "a", "preserved", transferred=True, verified=True, sha256="ab", size=3)
    assert [(i["path"], i["state"], i["verified"]) for i in made.items()] == [("a", "preserved", 1)]
    made.done("r1", "c" * 64)
    assert made.done_revisions() == {"r1": "c" * 64}
    assert '"state running"' in (made.folder / "log.ndjson").read_text(encoding="utf-8")
