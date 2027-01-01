"""`av aero`: ISA atmosphere, non-dimensional numbers, simulation-case indexing (V1.8.0)."""
import json
import zipfile

import pytest
from click.testing import CliRunner

from python.av_areas.research.service import aero
from python.av_cli.main import cli
from python.av_engine.sci.formats import SciError


def run(*args):
    return CliRunner().invoke(cli, list(args))


def run_json(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, json.loads(result.output)


# --- ISA ------------------------------------------------------------------------------------

@pytest.mark.parametrize("h, temperature, pressure, density", [
    (0, 288.15, 101325.0, 1.225),
    (11000, 216.65, 22632.06, 0.36392),
    (20000, 216.65, 5474.889, 0.088035),
    (32000, 228.65, 868.0187, 0.013225),
    (47000, 270.65, 110.9063, 0.0014276),
    (51000, 270.65, 66.93887, 0.00086160),
    (71000, 214.65, 3.956420, 0.000064211),
    (84852, 186.946, 0.37338, 0.0000069579),
])
def test_isa_matches_the_standard_tables(h, temperature, pressure, density):
    row = aero.isa(h, geopotential=True)
    assert row["temperature_k"] == pytest.approx(temperature, rel=2e-5)
    assert row["pressure_pa"] == pytest.approx(pressure, rel=2e-4)
    assert row["density_kg_m3"] == pytest.approx(density, rel=2e-3)


def test_isa_derived_quantities_and_geometric_altitude():
    sl = aero.isa(0.0)
    assert sl["speed_of_sound_m_s"] == pytest.approx(340.294, rel=1e-5)
    assert sl["dynamic_viscosity_pa_s"] == pytest.approx(1.7894e-5, rel=1e-3)
    assert sl["kinematic_viscosity_m2_s"] == pytest.approx(1.4607e-5, rel=1e-3)
    geometric = aero.isa(11000.0)                          # 11 km geometric is ~10.981 km geopotential
    assert geometric["geopotential_m"] == pytest.approx(10981.0, abs=0.5)
    assert geometric["temperature_k"] == pytest.approx(216.65 + 6.5 * 0.019, abs=0.01)


def test_isa_delta_t_changes_density_not_pressure():
    warm = aero.isa(0.0, delta_t=15.0)
    assert warm["pressure_pa"] == pytest.approx(101325.0) and warm["temperature_k"] == pytest.approx(303.15)
    assert warm["density_kg_m3"] == pytest.approx(101325.0 / (287.05287 * 303.15))


def test_isa_range_is_enforced():
    for altitude in (-6000.0, 90000.0):
        with pytest.raises(SciError, match="out of range"):
            aero.isa(altitude)


def test_cli_isa_units_and_json():
    result, env = run_json("aero", "isa", "36089.24", "--unit", "ft", "--geopotential")
    assert result.exit_code == 0 and env["data"]["temperature_k"] == pytest.approx(216.65, abs=0.01)
    assert "288.150 K" in run("aero", "isa", "0").output
    result, env = run_json("aero", "isa", "100000")
    assert result.exit_code == 15 and "out of range" in env["error"]["message"]


# --- non-dimensional numbers ----------------------------------------------------------------

def test_nondim_from_the_atmosphere_and_explicit_fluid():
    result, env = run_json("aero", "nondim", "--velocity", "100", "--length", "1", "--altitude", "0")
    data = env["data"]
    assert result.exit_code == 0
    assert data["mach"] == pytest.approx(100 / 340.294, rel=1e-4) and data["dynamic_pressure_pa"] == pytest.approx(6125.0)
    assert data["reynolds"] == pytest.approx(1.225 * 100 / 1.7894e-5, rel=2e-3)
    _, explicit = run_json("aero", "nondim", "--velocity", "100", "--length", "1", "--rho", "1.225", "--mu", "1.7894e-5",
                           "--temperature", "288.15", "--mean-free-path", "6.6e-8")
    assert explicit["data"]["reynolds"] == pytest.approx(data["reynolds"], rel=2e-3)
    assert explicit["data"]["knudsen"] == pytest.approx(6.6e-8)


def test_nondim_imperial_and_unit_strings():
    pytest.importorskip("pint")
    _, si = run_json("aero", "nondim", "--velocity", "100", "--length", "1", "--altitude", "0")
    _, imperial = run_json("aero", "nondim", "--velocity", "328.084", "--length", "3.28084", "--altitude", "0",
                           "--unit-system", "imperial")
    assert imperial["data"]["reynolds"] == pytest.approx(si["data"]["reynolds"], rel=1e-5)
    _, strings = run_json("aero", "nondim", "--velocity", "194.384 kt", "--length", "100 cm", "--altitude", "0 m")
    assert strings["data"]["mach"] == pytest.approx(si["data"]["mach"], rel=1e-4)
    _, cold = run_json("aero", "nondim", "--velocity", "1", "--length", "1", "--rho", "1", "--mu", "1e-5", "--temperature", "-56.5 degC")
    assert cold["data"]["temperature_k"] == pytest.approx(216.65)


def test_nondim_argument_errors():
    for args, text in ((["--velocity", "1", "--length", "1"], "--altitude"),
                       (["--velocity", "1", "--length", "1", "--altitude", "0", "--rho", "1"], "not both"),
                       (["--velocity", "abc", "--length", "1", "--altitude", "0"], "not a number"),
                       (["--velocity", "1", "--length", "0", "--altitude", "0"], "positive")):
        result, env = run_json("aero", "nondim", *args)
        assert result.exit_code == 15 and text in env["error"]["message"], env


# --- simulation cases -------------------------------------------------------------------------

def make_openfoam(root, *, with_solver_info=True):
    case = root / "wing"
    (case / "system").mkdir(parents=True)
    (case / "system" / "controlDict").write_text("FoamFile {}\napplication     simpleFoam;\nendTime         500;\ndeltaT          1;\n", encoding="utf-8")
    poly = case / "constant" / "polyMesh"
    poly.mkdir(parents=True)
    (poly / "owner").write_text('FoamFile\n{\n    note "nPoints:1000  nCells:400  nFaces:1700  nInternalFaces:1500";\n}\n', encoding="utf-8")
    (poly / "boundary").write_text("FoamFile {}\n2\n(\n    inlet\n    {\n        type            patch;\n        nFaces          20;\n    }\n"
                                   "    wall\n    {\n        type            wall;\n    }\n)\n", encoding="utf-8")
    if with_solver_info:
        info = case / "postProcessing" / "solverInfo" / "0"
        info.mkdir(parents=True)
        (info / "solverInfo.dat").write_text("# Solver information\n#\n# Time Ux_solver Ux_initial Ux_final Ux_iters p_solver p_initial p_final p_iters\n"
                                             "1 smooth 0.5 0.01 3 GAMG 0.8 0.02 5\n499 smooth 2e-6 1e-7 1 GAMG 4e-6 1e-7 2\n500 smooth 1e-6 1e-8 1 GAMG 3e-6 1e-8 2\n", encoding="utf-8")
    else:
        (case / "log.simpleFoam").write_text("Time = 9\nSolving for Ux, Initial residual = 0.01, Final residual = 1e-4, No Iterations 2\n"
                                             "Time = 10\nSolving for Ux, Initial residual = 3e-3, Final residual = 1e-4, No Iterations 2\n", encoding="utf-8")
    return case


def test_openfoam_case_is_summarised(tmp_path):
    case = make_openfoam(tmp_path)
    assert aero.detect_solver(case) == "openfoam"
    summary = aero.summarise_case(case, "openfoam", converged_below=1e-5)
    assert summary["application"] == "simpleFoam" and summary["mesh"] == {"nPoints": 1000, "nCells": 400, "nFaces": 1700, "nInternalFaces": 1500}
    assert summary["patches"] == [{"name": "inlet", "type": "patch"}, {"name": "wall", "type": "wall"}]
    assert summary["residuals"] == {"Ux": 1e-6, "p": 3e-6} and summary["iterations"] == 500
    assert summary["converged"] is True and summary["max_residual"] == 3e-6
    assert summary["residual_history"]["Ux"] == [0.5, 2e-6, 1e-6]
    assert aero.summarise_case(case, "openfoam", converged_below=1e-7)["converged"] is False


def test_openfoam_falls_back_to_the_solver_log(tmp_path):
    summary = aero.summarise_case(make_openfoam(tmp_path, with_solver_info=False), "openfoam", converged_below=1e-5)
    assert summary["residuals"] == {"Ux": 3e-3} and summary["iterations"] == 10 and summary["converged"] is False


def test_su2_case_reads_config_and_history(tmp_path):
    case = tmp_path / "su2case"
    case.mkdir()
    (case / "inv.cfg").write_text("% comment\nSOLVER= EULER\nMACH_NUMBER= 0.8\nAOA= 1.25 % trailing\nITER= 100\n", encoding="utf-8")
    (case / "history.csv").write_text('"Inner_Iter","rms[Rho]","rms[RhoU]","CL","CD"\n0,-3.0,-3.5,0.1,0.02\n99,-6.0,-6.5,0.25,0.012\n', encoding="utf-8")
    assert aero.detect_solver(case) == "su2"
    summary = aero.summarise_case(case, "su2", converged_below=1e-5)
    assert summary["settings"]["SOLVER"] == "EULER" and summary["settings"]["AOA"] == "1.25"
    assert summary["residuals"]["rms[Rho]"] == pytest.approx(1e-6) and summary["coefficients"] == {"CL": 0.25, "CD": 0.012}
    assert summary["iterations"] == 99 and summary["converged"] is True


def test_cgns_walk(tmp_path):
    h5py = pytest.importorskip("h5py")
    path = tmp_path / "wing.cgns"
    with h5py.File(path, "w") as f:
        for name, label in (("Base", "CGNSBase_t"), ("Base/Zone", "Zone_t"), ("Base/Zone/FlowSolution", "FlowSolution_t"),
                            ("Base/Zone/ZoneBC", "ZoneBC_t"), ("Base/Zone/ZoneBC/inlet", "BC_t")):
            f.create_group(name).attrs["label"] = label.encode()
        f.create_dataset("Base/Zone/FlowSolution/Pressure", data=[1.0, 2.0]).attrs["label"] = b"DataArray_t"
    assert aero.detect_solver(path) == "cgns"
    summary = aero.summarise_case(path, "cgns", converged_below=1e-5)
    assert (summary["bases"], summary["zones"], summary["solutions"], summary["boundary_conditions"]) == (1, 1, 1, 1)
    assert summary["solution_fields"] == ["Pressure"]


FMU_XML = """<?xml version="1.0"?>
<fmiModelDescription fmiVersion="2.0" modelName="Pendulum" guid="{abc}">
  <UnitDefinitions><Unit name="rad"><BaseUnit rad="1"/></Unit></UnitDefinitions>
  <ModelVariables>
    <ScalarVariable name="theta" causality="output" variability="continuous"><Real unit="rad"/></ScalarVariable>
    <ScalarVariable name="m" causality="parameter" variability="fixed"><Real unit="kg"/></ScalarVariable>
  </ModelVariables>
</fmiModelDescription>"""


def make_fmu(path, xml=FMU_XML):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("modelDescription.xml", xml)
    return path


def test_fmu_variables(tmp_path):
    fmu = make_fmu(tmp_path / "pendulum.fmu")
    assert aero.detect_solver(fmu) == "fmu"
    summary = aero.summarise_case(fmu, "fmu", converged_below=1e-5)
    assert summary["fmi_version"] == "2.0" and summary["model_name"] == "Pendulum" and summary["variable_count"] == 2
    assert summary["variables"][0] == {"name": "theta", "causality": "output", "variability": "continuous", "type": "Real", "unit": "rad"}
    assert summary["converged"] is False and aero.sim_metrics(summary) == {"sim.variables": 2}


def test_fmu_rejects_bad_files(tmp_path):
    (tmp_path / "notzip.fmu").write_bytes(b"nope")
    with pytest.raises(SciError, match="not an FMU"):
        aero.summarise_case(tmp_path / "notzip.fmu", "fmu", converged_below=1)
    with pytest.raises(SciError, match="not valid XML"):
        aero.summarise_case(make_fmu(tmp_path / "bad.fmu", "<a>"), "fmu", converged_below=1)


def test_cli_sim_indexes_and_commits(repo):
    case = make_openfoam(repo)
    result, env = run_json("aero", "sim", "wing")
    assert result.exit_code == 0 and env["data"]["solver"] == "openfoam" and "committed" not in env["data"]
    assert (case / ".av-sim.json").is_file()
    assert json.loads((case / ".av-sim.json").read_text(encoding="utf-8"))["application"] == "simpleFoam"
    result, env = run_json("aero", "sim", "wing", "--commit", "--tag", "baseline")
    assert result.exit_code == 0 and env["data"]["committed"]
    from python.av_engine.history import collect_all_commits, load_commit_local

    newest = collect_all_commits(repo, 1)[0]
    assert {"sim:openfoam", "baseline"} <= set(newest["tags"])
    assert newest["metrics"]["sim.converged"] == 1 and newest["metrics"]["sim.residual.Ux"] == pytest.approx(1e-6)
    assert newest["metrics"]["sim.nCells"] == 400 and newest["metrics"]["sim.iterations"] == 500
    tree = load_commit_local(repo, newest["hash"])["tree"]
    assert "wing/system/controlDict" in tree and "wing/.av-sim.json" in tree


def test_cli_sim_errors_and_text(repo, tmp_path_factory):
    (repo / "empty").mkdir()
    result, env = run_json("aero", "sim", "empty")
    assert result.exit_code == 15 and "cannot tell the solver" in env["error"]["message"]
    result, env = run_json("aero", "sim", "empty", "--solver", "openfoam")
    assert result.exit_code == 15 and "not a openfoam case" in env["error"]["message"]
    for solver in ("su2", "cgns", "fmu"):
        result, env = run_json("aero", "sim", "empty", "--solver", solver)
        assert result.exit_code == 15, (solver, result.output)
    outside = make_openfoam(tmp_path_factory.mktemp("outside"))
    result, env = run_json("aero", "sim", str(outside), "--commit")
    assert result.exit_code == 15 and "inside the repository" in env["error"]["message"]
    text = run("aero", "sim", str(outside))
    assert text.exit_code == 0 and "converged" in text.output and "Ux" in text.output
