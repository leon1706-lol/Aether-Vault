"""aero case readers' malformed-data branches and physics spec/mask/sum/residual/uq errors."""
import sys
import zipfile
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from python.av_areas.research.service import aero  # noqa: E402
from python.av_areas.research.service import physics  # noqa: E402
from python.av_engine.sci.formats import MissingExtra, SciError  # noqa: E402


def test_quantities_and_solver_detection(tmp_path, monkeypatch):
    assert aero.parse_quantity(3, "m", "length") == 3.0
    (tmp_path / "m.fmu").write_bytes(b"")
    (tmp_path / "m.cgns").write_bytes(b"")
    assert aero.detect_solver(tmp_path / "m.fmu") == "fmu" and aero.detect_solver(tmp_path / "m.cgns") == "cgns"
    folder = tmp_path / "case"
    folder.mkdir()
    (folder / "mesh.cgns").write_bytes(b"")
    assert aero.detect_solver(folder) == "cgns"
    (folder / "a.cfg").write_text("SOLVER= EULER")
    original = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(OSError("denied")) if self.suffix == ".cfg" else original(self, *a, **k))
    assert aero._is_su2_cfg(folder / "a.cfg") is False


def test_openfoam_residual_files_with_garbage_columns(tmp_path):
    control = tmp_path / "system"
    control.mkdir()
    (control / "controlDict").write_text("application simpleFoam;\n")
    info = tmp_path / "postProcessing" / "solverInfo"
    info.mkdir(parents=True)
    (info / "solverInfo.dat").write_text("# Time p_initial\nabc zzz\nabc zzz\n")
    out = aero._openfoam(tmp_path)
    assert out["residuals"] == {} and out["iterations"] is None


def test_su2_history_rows_with_unparseable_cells(tmp_path):
    (tmp_path / "a.cfg").write_text("SOLVER= EULER\n")
    (tmp_path / "history.csv").write_text('"Inner_Iter","rms[Rho]","CL","note"\n1,-3,0.1,x\nbad,-4,0.2,y\n2,-5\n')
    out = aero._su2(tmp_path)
    assert out["iterations"] is None or isinstance(out["iterations"], int)
    assert "rms[Rho]" in out["residuals"]


def test_cgns_without_h5py_and_oversized_fmu(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "h5py", None)
    case = tmp_path / "m.cgns"
    case.write_bytes(b"")
    with pytest.raises(MissingExtra):
        aero._cgns(case)
    fmu = tmp_path / "big.fmu"
    with zipfile.ZipFile(fmu, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("modelDescription.xml", "a" * 5_000_001)
    with pytest.raises(SciError, match="larger than 5 MB"):
        aero._fmu(fmu)


def test_sim_metrics_include_coefficients():
    assert aero.sim_metrics({"coefficients": {"CL": 0.4}})["sim.CL"] == 0.4


def test_physics_missing_numpy_and_yaml(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    with pytest.raises(MissingExtra):
        physics._np()
    monkeypatch.delitem(sys.modules, "numpy")
    spec = tmp_path / "s.yaml"
    spec.write_text("a: 1\n")
    monkeypatch.setitem(sys.modules, "yaml", None)
    with pytest.raises(SciError, match="PyYAML"):
        physics.load_spec(str(spec))


class Ref:
    name = "mask"

    def __init__(self, data):
        self._data = np.asarray(data)

    def read(self):
        return self._data


def test_mask_length_must_match_the_reference():
    with pytest.raises(SciError, match="mask has 2 elements"):
        physics._masked(Ref([1, 2, 3]), np.array([True, False]))


def test_check_rules_report_shape_and_residual_errors(tmp_path, monkeypatch):
    data = tmp_path / "d.npz"
    np.savez(data, a=np.ones((2, 3)), b=np.ones(3))
    spec = {"checks": [
        {"type": "sum", "field": "a", "vs": "b", "axis": 0},
        {"type": "residual", "function": "badmod_zz:f"},
    ]}
    report = physics.run_checks(str(data), spec)
    assert report["failed"] == 2
    assert "sum shapes differ" in report["checks"][0]["error"]
    module = tmp_path / "resmod.py"
    module.write_text("from python.av_engine.sci.formats import SciError\n\ndef f(fields):\n    raise SciError('inner')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    out = physics.run_checks(str(data), {"checks": [{"type": "residual", "function": "resmod:f"}]})
    assert out["checks"][0]["error"] == "inner"


def test_uq_requires_fields_in_both_files(tmp_path):
    samples, truth = tmp_path / "s.npz", tmp_path / "t.npz"
    np.savez(samples, u=np.ones((4, 5)))
    np.savez(truth, u=np.ones(5))
    with pytest.raises(SciError, match="must be in both"):
        physics.uq(str(samples), str(truth), level=0.9, fields=["v"])
