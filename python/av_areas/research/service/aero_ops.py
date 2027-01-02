"""Aerospace operations: the ISA atmosphere, flow numbers and the index of a simulation case."""
from __future__ import annotations

import json
import os
from pathlib import Path

from av_core.errors import AVError
from av_engine.sci.formats import SciError
from av_engine.treecommit import commit_scoped_paths

from .. import contracts
from . import aero
from .inputs import reading, repository


def isa(request: contracts.IsaAtmosphere, context) -> dict:
    metres = request.altitude * (aero.FT if request.unit == "ft" else 1.0)
    with reading():
        return aero.isa(metres, geopotential=request.geopotential, delta_t=request.delta_t)


def nondim(request: contracts.FlowNumbers, context) -> dict:
    imperial = request.unit_system == "imperial"

    def length_like(text: str, unit: str, option: str) -> float:
        """A bare number is in feet (or ft/s) when the caller chose imperial units."""
        if imperial and is_number(text):
            return float(text) * aero.FT
        return aero.parse_quantity(text, unit, option)

    with reading():
        velocity = length_like(request.velocity, "m/s", "--velocity")
        length = length_like(request.length, "m", "--length")
        if request.altitude is not None:
            if any(x is not None for x in (request.rho, request.mu, request.temperature)):
                raise SciError("give either --altitude, or --rho with --mu and --temperature, not both")
            atmosphere = aero.isa(length_like(request.altitude, "m", "--altitude"))
            fluid = (atmosphere["density_kg_m3"], atmosphere["dynamic_viscosity_pa_s"], atmosphere["temperature_k"])
        elif None in (request.rho, request.mu, request.temperature):
            raise SciError("give --altitude, or all of --rho, --mu and --temperature")
        else:
            temperature = aero.parse_quantity(request.temperature, "K", "--temperature")
            fluid = (aero.parse_quantity(request.rho, "kg/m^3", "--rho"),
                     aero.parse_quantity(request.mu, "Pa*s", "--mu"), temperature)
        free_path = (aero.parse_quantity(request.mean_free_path, "m", "--mean-free-path")
                     if request.mean_free_path else None)
        return aero.nondim(velocity=velocity, length=length, rho=fluid[0], mu=fluid[1], temperature=fluid[2],
                           mean_free_path=free_path)


def is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def index_simulation(request: contracts.IndexSimulation, context) -> dict:
    """Write the summary of the case next to it; with `commit`, record both with the sim.* metrics."""
    path = Path(request.case).resolve()
    chosen = aero.detect_solver(path) if request.solver == "auto" else request.solver
    if chosen is None:
        raise AVError("validation", f"cannot tell the solver of {request.case}: expected system/controlDict (OpenFOAM), "
                                    "a SU2 .cfg, a .cgns or .fmu file; pass --solver")
    with reading():
        summary = aero.summarise_case(path, chosen, converged_below=request.converged_below)
    summary_path = (path / ".av-sim.json") if path.is_dir() else path.with_name(path.name + ".av-sim.json")
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8", newline="\n")
    summary["summary_file"] = str(summary_path)
    metrics = aero.sim_metrics(summary)
    summary["metrics"] = metrics
    if request.commit:
        root = repository(context)
        try:
            rels = [str(p.relative_to(root.resolve())).replace(os.sep, "/") for p in (path, summary_path)]
        except ValueError:
            raise AVError("validation", "--commit needs the case inside the repository") from None
        tags = tuple(t for t in (f"sim:{chosen}", request.tag) if t)
        summary["committed"] = commit_scoped_paths(root, rels, f"simulation case {path.name} ({chosen})", tags=tags,
                                                   metrics=metrics, result_sink=lambda _result: None)
    return summary
