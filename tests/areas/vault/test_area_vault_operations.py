"""The vault area through `operations.run`, without the command line: what every surface of it does underneath."""
from __future__ import annotations

import pytest

from av_areas.vault import area, contracts
from av_core import operations
from av_core.errors import AVError
from av_sdk import Repo


def test_every_operation_resolves_to_a_service_function():
    for operation in area.AREA.operations:
        assert callable(operations.resolve(operation)), operation.id


def test_a_branch_made_through_the_operation_is_listed(tmp_path):
    repo = Repo.init(tmp_path / "r")
    (tmp_path / "r" / "a.txt").write_text("a")
    repo.add("a.txt")
    tip = repo.commit("first", no_upload=True)["hash"]
    context = operations.Context(root=repo.path)

    assert operations.run(area.CREATE_BRANCH, contracts.OneName("side"), context) == {"created": "side", "at": tip}
    names = [branch["name"] for branch in operations.run(area.LIST_BRANCHES, contracts.Nothing(), context)["branches"]]
    assert names == ["main", "side"]
    assert operations.run(area.STATUS, contracts.Nothing(), context)["branch"] == "main"


@pytest.mark.parametrize("operation, request_", [
    (area.LIST_BRANCHES, contracts.Nothing()),
    (area.STATUS, contracts.Nothing()),
    (area.SHOW_COMMIT, contracts.Rev()),
])
def test_what_needs_a_repository_says_so_when_there_is_none(tmp_path, monkeypatch, operation, request_):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(AVError) as refused:
        operations.run(operation, request_, operations.Context())
    assert refused.value.code == "not_a_repo"


def test_a_name_a_branch_cannot_have_is_refused(tmp_path):
    repo = Repo.init(tmp_path / "r")
    with pytest.raises(AVError) as refused:
        operations.run(area.CREATE_BRANCH, contracts.OneName("bad name~"), operations.Context(root=repo.path))
    assert refused.value.code == "validation"
