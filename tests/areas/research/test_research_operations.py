"""The research area through `operations.run`, without the command line: refusals are `AVError`, results are plain data."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from av_areas.research import area, contracts
from av_areas.research.service import math_ops
from av_cli.main import cli
from av_core import operations
from av_core.errors import AVError
from av_sdk import Repo
from av_sdk.repo import SDKError


def _run(operation, request, root=None):
    return operations.run(operation, request, operations.Context(root=root))


def test_every_operation_resolves_to_a_service_function():
    assert all(callable(operations.resolve(operation)) for operation in area.AREA.operations)


def test_a_calculation_needs_no_repository():
    assert _run(area.ISA, contracts.IsaAtmosphere(0.0))["temperature_k"] == pytest.approx(288.15)
    feet = _run(area.NONDIM, contracts.FlowNumbers("100", "1", altitude="0", unit_system="imperial"))
    metres = _run(area.NONDIM, contracts.FlowNumbers("100 ft/s", "1 ft", altitude="0"))
    assert feet["reynolds"] == pytest.approx(metres["reynolds"])


@pytest.mark.parametrize("request_, message", [
    (contracts.FlowNumbers("1", "1", altitude="0", rho="1"), "not both"),
    (contracts.FlowNumbers("1", "1", rho="1"), "all of --rho"),
])
def test_a_flow_without_one_fluid_is_refused(request_, message):
    with pytest.raises(AVError, match=message):
        _run(area.NONDIM, request_)


def test_no_pairs_are_refused_instead_of_dividing_by_zero(tmp_path, monkeypatch):
    with pytest.raises(AVError, match="no pairs"):
        _run(area.EQUIVALENCE, contracts.Equivalence([], []))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "empty.jsonl").write_text("\n", encoding="utf-8")
    result = CliRunner().invoke(cli, ["--output", "json", "math", "sympy", "--file", "empty.jsonl"])
    assert result.exit_code == 15 and json.loads(result.output)["error"]["code"] == "validation"


def test_a_comparison_needs_a_known_ref_and_a_project_inside_the_repository(tmp_path):
    root = Repo.init(tmp_path / "r").path
    (root / "p").mkdir()
    with pytest.raises(AVError, match="unknown ref"):
        _run(area.LEAN, contracts.LeanProject(str(root / "p"), build=False, diff_ref="nope"), root)
    with pytest.raises(AVError, match="inside the repository"):
        _run(area.LEAN, contracts.LeanProject(str(tmp_path), build=False, diff_ref="main"), root)
    with pytest.raises(AVError) as caught:
        _run(area.LEAN, contracts.LeanProject(str(root / "p"), build=False, diff_ref="main"))
    assert caught.value.code == "not_a_repo"


def test_the_old_name_of_the_committed_inventory_stays():
    assert math_ops.committed_inventory.__name__ == "committed_inventory"


class _Answer:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


class _Registry:
    server_url = "http://reg"

    def __init__(self):
        self.asked, self.status, self.up = [], 200, True
        self.session = self

    def server_available(self):
        return self.up

    def get(self, url, **kwargs):
        self.asked.append((url, kwargs.get("params")))
        return _Answer(self.status, {"causal_links": [{"id": 1}], "matches": [{"run_id": "r"}]})

    def post(self, url, **kwargs):
        self.asked.append((url, kwargs.get("json")))
        return _Answer(self.status, {"status": "created", "id": 7})


def test_links_and_search_ask_the_registry(tmp_path, monkeypatch):
    registry = _Registry()
    monkeypatch.setattr("av_engine.remote.registry", lambda root: registry)
    repo = Repo.init(tmp_path / "r")
    assert repo.lineage_link("commit", "abc", "loss", effect_delta=-0.1) == {"status": "created", "id": 7}
    assert registry.asked[-1][1]["effect_delta"] == -0.1
    assert repo.search_runs("loss", direction="down") == [{"run_id": "r"}]
    shown = _run(area.SHOW_LINKS, contracts.ShowLinks("abc"), repo.path)
    assert shown == {"causal_links": [{"id": 1}]} and registry.asked[-1][1]["cause_ref"] == "abc"
    registry.status = 422
    with pytest.raises(SDKError, match="rejected the causal link"):
        repo.lineage_link("commit", "abc", "loss")
    registry.up = False
    with pytest.raises(SDKError) as caught:
        repo.search_runs("loss")
    assert caught.value.code == "unreachable_queued"


def test_the_sdk_reads_a_returns_file(tmp_path):
    pytest.importorskip("numpy")
    repo = Repo.init(tmp_path / "r")
    data = tmp_path / "r.csv"
    data.write_text("ret\n0.01\n-0.02\n0.03\n0.01\n", encoding="utf-8")
    found = repo.quant_metrics(data, returns_col="ret")
    assert found["recorded_metrics"]["quant.sharpe"] == found["metrics"]["sharpe"]
    with pytest.raises(SDKError, match="no-such"):
        repo.quant_metrics(data, returns_col="no-such")
