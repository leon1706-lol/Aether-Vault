"""Aerospace helpers (V1.8.0): the ISA 1976 atmosphere, non-dimensional flow numbers, and indexers
that summarise OpenFOAM / SU2 / CGNS / FMU simulation cases into plain data."""
from __future__ import annotations

import csv
import math
import re
import zipfile
from pathlib import Path

from av_engine.sci.formats import SciError

R_AIR = 287.05287          # J/(kg K), specific gas constant of dry air
GAMMA = 1.4
G0 = 9.80665
EARTH_R = 6356766.0        # m, radius used by the geopotential definition
FT = 0.3048
SUTHERLAND_MU0, SUTHERLAND_S = 1.458e-6, 110.4

# (base geopotential height m, base temperature K, base pressure Pa, lapse rate K/m) per ISA 1976 layer
_LAYERS = [
    (0.0, 288.15, 101325.0, -0.0065),
    (11000.0, 216.65, 22632.06, 0.0),
    (20000.0, 216.65, 5474.889, 0.001),
    (32000.0, 228.65, 868.0187, 0.0028),
    (47000.0, 270.65, 110.9063, 0.0),
    (51000.0, 270.65, 66.93887, -0.0028),
    (71000.0, 214.65, 3.956420, -0.002),
]
_H_TOP = 84852.0           # geopotential metres at the 86 km geometric top


def isa(altitude_m: float, *, geopotential: bool = False, delta_t: float = 0.0) -> dict:
    """ISA 1976 properties at `altitude_m` (geometric unless `geopotential`), valid -5 km..86 km.
    `delta_t` shifts temperature (a non-standard day) while pressure stays the standard value at
    that altitude, so density and sound speed follow the warmer or colder air."""
    h = altitude_m if geopotential else EARTH_R * altitude_m / (EARTH_R + altitude_m)
    if h < -5000.0 or h > _H_TOP + 1e-6:
        raise SciError(f"altitude out of range: ISA 1976 here covers -5 km to 86 km geometric ({altitude_m:g} m given)")
    base = max((layer for layer in _LAYERS if layer[0] <= h), key=lambda layer: layer[0], default=_LAYERS[0])
    hb, tb, pb, lapse = base
    temperature = tb + lapse * (h - hb)
    if lapse == 0.0:
        pressure = pb * math.exp(-G0 * (h - hb) / (R_AIR * tb))
    else:
        pressure = pb * (temperature / tb) ** (-G0 / (R_AIR * lapse))
    t_actual = temperature + delta_t
    rho = pressure / (R_AIR * t_actual)
    mu = SUTHERLAND_MU0 * t_actual ** 1.5 / (t_actual + SUTHERLAND_S)
    return {"altitude_m": altitude_m, "geopotential_m": h, "temperature_k": t_actual, "pressure_pa": pressure,
            "density_kg_m3": rho, "speed_of_sound_m_s": math.sqrt(GAMMA * R_AIR * t_actual),
            "dynamic_viscosity_pa_s": mu, "kinematic_viscosity_m2_s": mu / rho, "delta_t_k": delta_t}


def parse_quantity(text: str | float, default_unit: str, what: str) -> float:
    """A number in `default_unit`, or '<number> <unit>' converted to it (units need the sci extra)."""
    if isinstance(text, (int, float)):
        return float(text)
    try:
        return float(text)
    except ValueError:
        pass
    from av_engine.sci import units

    value, _, unit = text.strip().partition(" ")
    try:
        return units.convert(float(value), unit.strip(), default_unit)
    except ValueError:
        raise SciError(f"{what}: '{text}' is not a number or '<number> <unit>'") from None


def nondim(*, velocity: float, length: float, rho: float, mu: float, temperature: float,
           mean_free_path: float | None = None) -> dict:
    """Reynolds, Mach, dynamic pressure (and Knudsen) from SI inputs."""
    if length <= 0 or mu <= 0 or rho <= 0 or temperature <= 0:
        raise SciError("length, density, viscosity and temperature must be positive")
    a = math.sqrt(GAMMA * R_AIR * temperature)
    out = {"velocity_m_s": velocity, "length_m": length, "density_kg_m3": rho, "viscosity_pa_s": mu,
           "temperature_k": temperature, "speed_of_sound_m_s": a, "reynolds": rho * velocity * length / mu,
           "mach": velocity / a, "dynamic_pressure_pa": 0.5 * rho * velocity ** 2}
    if mean_free_path is not None:
        out["knudsen"] = mean_free_path / length
    return out


# --- simulation cases -----------------------------------------------------------------------

def detect_solver(case: Path) -> str | None:
    if case.is_file():
        return {".fmu": "fmu", ".cgns": "cgns"}.get(case.suffix.lower())
    if (case / "system" / "controlDict").is_file():
        return "openfoam"
    if any(_is_su2_cfg(p) for p in case.glob("*.cfg")):
        return "su2"
    if any(case.glob("*.cgns")):
        return "cgns"
    return None


def _is_su2_cfg(path: Path) -> bool:
    try:
        return re.search(r"^\s*SOLVER\s*=", path.read_text(encoding="utf-8", errors="replace"), re.M) is not None
    except OSError:
        return False


def summarise_case(case: Path, solver: str, *, converged_below: float) -> dict:
    parsers = {"openfoam": _openfoam, "su2": _su2, "cgns": _cgns, "fmu": _fmu}
    try:
        summary = parsers[solver](case)
    except (OSError, StopIteration):
        raise SciError(f"{case.name} is not a {solver} case: its required files are missing or unreadable") from None
    residuals = summary.get("residuals") or {}
    worst = max(residuals.values()) if residuals else None
    summary.update(solver=solver, case=case.name, converged_below=converged_below, max_residual=worst,
                   converged=bool(residuals) and worst is not None and worst <= converged_below)
    return summary


_FOAM_VALUE = r"^\s*{key}\s+([^;]+);"


def _foam_get(text: str, key: str) -> str | None:
    match = re.search(_FOAM_VALUE.format(key=re.escape(key)), text, re.M)
    return match.group(1).strip() if match else None


def _openfoam(case: Path) -> dict:
    control = (case / "system" / "controlDict").read_text(encoding="utf-8", errors="replace")
    out: dict = {"application": _foam_get(control, "application"),
                 "end_time": _foam_get(control, "endTime"), "delta_t": _foam_get(control, "deltaT")}
    owner = case / "constant" / "polyMesh" / "owner"
    if owner.is_file():
        head = owner.read_text(encoding="utf-8", errors="replace")[:2000]
        note = re.search(r'note\s+"([^"]*)"', head)
        counts = dict(re.findall(r"(\w+):(\d+)", note.group(1))) if note else {}
        out["mesh"] = {k: int(v) for k, v in counts.items()}
    boundary = case / "constant" / "polyMesh" / "boundary"
    if boundary.is_file():
        text = boundary.read_text(encoding="utf-8", errors="replace")
        out["patches"] = [{"name": m.group(1), "type": (re.search(r"type\s+(\w+);", m.group(2)) or [None, None])[1]}
                          for m in re.finditer(r"^\s{4}(\w+)\s*\{(.*?)\}", text, re.M | re.S)]
    residuals: dict[str, float] = {}
    history: dict[str, list[float]] = {}
    iterations = None
    for dat in sorted(case.glob("postProcessing/**/solverInfo*.dat")):
        lines = [ln for ln in dat.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        header = [ln for ln in lines if ln.startswith("#")][-1].lstrip("# ").split() if any(ln.startswith("#") for ln in lines) else []
        rows = [ln.split() for ln in lines if not ln.startswith("#")]
        for col, name in enumerate(header):
            if name.endswith("_initial") and rows:
                field = name[: -len("_initial")]
                try:
                    series = [float(r[col]) for r in rows if len(r) > col]
                except ValueError:
                    continue
                if series:
                    residuals[field], history[field] = series[-1], series
        if rows:
            try:
                iterations = int(float(rows[-1][0]))
            except ValueError:
                pass
    if not residuals:
        for log in sorted(case.glob("log.*")):
            text = log.read_text(encoding="utf-8", errors="replace")
            for field, value in re.findall(r"Solving for (\w+), Initial residual = ([0-9.eE+-]+)", text):
                residuals[field] = float(value)
                history.setdefault(field, []).append(float(value))
            times = re.findall(r"^Time = ([0-9.eE+-]+)", text, re.M)
            if times:
                iterations = int(float(times[-1]))
    out.update(residuals=residuals, iterations=iterations, residual_history={k: v[-200:] for k, v in history.items()})
    return out


def _su2(case: Path) -> dict:
    cfg = next(p for p in case.glob("*.cfg") if _is_su2_cfg(p))
    keys: dict[str, str] = {}
    for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split("%", 1)[0].strip()
        if "=" in line:
            key, _, value = line.partition("=")
            keys[key.strip()] = value.strip()
    wanted = ("SOLVER", "MATH_PROBLEM", "MACH_NUMBER", "AOA", "SIDESLIP_ANGLE", "REYNOLDS_NUMBER", "FREESTREAM_TEMPERATURE",
              "FREESTREAM_PRESSURE", "MESH_FILENAME", "ITER", "CFL_NUMBER", "CONV_RESIDUAL_MINVAL")
    out: dict = {"config": cfg.name, "settings": {k: keys[k] for k in wanted if k in keys}, "residuals": {}, "coefficients": {},
                 "iterations": None, "residual_history": {}}
    history = next(iter(sorted(case.glob("history*.csv"))), None)
    if history:
        with open(history, newline="", encoding="utf-8", errors="replace") as handle:
            rows = list(csv.reader(handle))
        if len(rows) > 1:
            names = [c.strip().strip('"') for c in rows[0]]
            last = rows[-1]
            for col, name in enumerate(names):
                try:
                    value = float(last[col])
                except (ValueError, IndexError):
                    continue
                series = []
                for r in rows[1:]:
                    try:
                        series.append(float(r[col]))
                    except (ValueError, IndexError):
                        pass
                if name.startswith(("rms[", "res[")):
                    out["residuals"][name] = 10.0 ** value  # SU2 history files hold log10(residual)
                    out["residual_history"][name] = [10.0 ** v for v in series[-200:]]
                elif name in ("CL", "CD", "CSF", "CMx", "CMy", "CMz", "CFx", "CFy", "CFz", "CEff"):
                    out["coefficients"][name] = value
                elif name in ("Inner_Iter", "Time_Iter", "Outer_Iter"):
                    out["iterations"] = int(value)
    return out


def _cgns(case: Path) -> dict:
    path = case if case.is_file() else next(case.glob("*.cgns"))
    try:
        import h5py
    except ImportError:
        from av_engine.sci.formats import MissingExtra

        raise MissingExtra("h5py", "aero", "CGNS files") from None
    counts = {"bases": 0, "zones": 0, "solutions": 0, "boundary_conditions": 0}
    fields: set[str] = set()
    labels = {"CGNSBase_t": "bases", "Zone_t": "zones", "FlowSolution_t": "solutions", "BC_t": "boundary_conditions"}
    with h5py.File(path, "r") as handle:
        def visit(name, node):
            raw = node.attrs.get("label")
            label = raw.decode() if isinstance(raw, bytes) else str(raw) if raw is not None else ""
            if label in labels:
                counts[labels[label]] += 1
            parent = name.rsplit("/", 2)
            if label == "DataArray_t" and len(parent) >= 2 and "FlowSolution" in name:
                fields.add(name.rsplit("/", 1)[-1])
        handle.visititems(visit)
    return {"file": path.name, **counts, "solution_fields": sorted(fields), "residuals": {}, "iterations": None}


def _fmu(case: Path) -> dict:
    import xml.etree.ElementTree as ET

    try:
        with zipfile.ZipFile(case) as archive:
            info = archive.getinfo("modelDescription.xml")
            if info.file_size > 5_000_000:
                raise SciError("modelDescription.xml is larger than 5 MB; refusing to parse it")
            root = ET.fromstring(archive.read("modelDescription.xml"))
    except (zipfile.BadZipFile, KeyError):
        raise SciError(f"{case.name} is not an FMU (a zip with modelDescription.xml)") from None
    except ET.ParseError as error:
        raise SciError(f"modelDescription.xml is not valid XML: {error}") from None
    variables = []
    for var in root.iter("ScalarVariable"):
        kind = next((child for child in var if child.tag in ("Real", "Integer", "Boolean", "String", "Enumeration")), None)
        variables.append({"name": var.get("name"), "causality": var.get("causality"), "variability": var.get("variability"),
                          "type": kind.tag if kind is not None else None, "unit": kind.get("unit") if kind is not None else None})
    units = {u.get("name"): [{c.tag: dict(c.attrib)} for c in u] for u in root.iter("Unit")}
    return {"fmi_version": root.get("fmiVersion"), "model_name": root.get("modelName"), "guid": root.get("guid"),
            "variables": variables, "variable_count": len(variables), "units": units, "residuals": {}, "iterations": None}


def sim_metrics(summary: dict) -> dict:
    out: dict = {}
    for name, value in (summary.get("residuals") or {}).items():
        out[f"sim.residual.{name}"] = value
    if summary.get("iterations") is not None:
        out["sim.iterations"] = summary["iterations"]
    if summary.get("max_residual") is not None:
        out["sim.max_residual"] = summary["max_residual"]
        out["sim.converged"] = 1 if summary["converged"] else 0
    for name, value in (summary.get("coefficients") or {}).items():
        out[f"sim.{name}"] = value
    mesh = summary.get("mesh") or {}
    for key in ("nCells", "nPoints", "nFaces"):
        if key in mesh:
            out[f"sim.{key}"] = mesh[key]
    if summary.get("variable_count") is not None:
        out["sim.variables"] = summary["variable_count"]
    return out
