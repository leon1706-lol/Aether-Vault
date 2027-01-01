"""av aero (V1.8.0): atmosphere and flow numbers, and indexing of CFD / system-simulation cases as
versioned artifacts (OpenFOAM, SU2, CGNS, FMU)."""
import json
import os
from pathlib import Path

import click

from av_engine.treecommit import commit_scoped_paths

from .core import current_output_mode, emit_json, ensure_repo, fail


def _science(call):
    from .sci.formats import SciError

    try:
        return call()
    except SciError as error:
        fail(None, "validation", str(error))


@click.group()
def aero() -> None:
    """Aerospace: ISA atmosphere, non-dimensional numbers, simulation-case indexing."""


@aero.command("isa")
@click.argument("altitude", type=float)
@click.option("--unit", type=click.Choice(["m", "ft"]), default="m", show_default=True)
@click.option("--geopotential", is_flag=True, help="ALTITUDE is geopotential, not geometric (table values use this).")
@click.option("--delta-t", type=float, default=0.0, show_default=True, help="Temperature offset in K (non-standard day).")
def aero_isa(altitude: float, unit: str, geopotential: bool, delta_t: float) -> None:
    """ISA 1976 atmosphere at ALTITUDE (-5 km to 86 km)."""
    from .domains import aero as domain

    metres = altitude * (domain.FT if unit == "ft" else 1.0)
    data = _science(lambda: domain.isa(metres, geopotential=geopotential, delta_t=delta_t))
    if current_output_mode() == "json":
        emit_json(None, "aero isa", data=data)
        return
    click.echo(f"altitude        {altitude:g} {unit}{' (geopotential)' if geopotential else ''}")
    for label, key, fmt in (("temperature", "temperature_k", "{:.3f} K"), ("pressure", "pressure_pa", "{:.2f} Pa"),
                            ("density", "density_kg_m3", "{:.6f} kg/m3"), ("speed of sound", "speed_of_sound_m_s", "{:.3f} m/s"),
                            ("dyn. viscosity", "dynamic_viscosity_pa_s", "{:.4e} Pa s"),
                            ("kin. viscosity", "kinematic_viscosity_m2_s", "{:.4e} m2/s")):
        click.echo(f"{label:<15} " + fmt.format(data[key]))


@aero.command("nondim")
@click.option("--velocity", required=True, help="Number (m/s, or ft/s with --unit-system imperial) or '<n> <unit>' such as '250 kt'.")
@click.option("--length", required=True, help="Reference length: number (m, or ft with imperial) or '<n> <unit>'.")
@click.option("--altitude", default=None, help="Take density, viscosity and temperature from ISA at this altitude (m, or ft with imperial).")
@click.option("--rho", default=None, help="Density in kg/m3 (with --mu and --temperature, instead of --altitude).")
@click.option("--mu", default=None, help="Dynamic viscosity in Pa s.")
@click.option("--temperature", default=None, help="Static temperature in K, or '<n> <unit>' such as '-56.5 degC'.")
@click.option("--mean-free-path", default=None, help="Molecular mean free path in m: also reports the Knudsen number.")
@click.option("--unit-system", type=click.Choice(["si", "imperial"]), default="si", show_default=True,
              help="Units of bare --velocity/--length/--altitude numbers.")
def aero_nondim(velocity: str, length: str, altitude: str | None, rho: str | None, mu: str | None,
                temperature: str | None, mean_free_path: str | None, unit_system: str) -> None:
    """Reynolds, Mach and dynamic pressure of a flow (plus Knudsen with --mean-free-path)."""
    from .domains import aero as domain

    imperial = unit_system == "imperial"
    speed_unit, length_unit = ("ft/s", "ft") if imperial else ("m/s", "m")

    def run():
        v = domain.parse_quantity(velocity, "m/s", "--velocity") if not (imperial and _bare(velocity)) else float(velocity) * domain.FT
        ell = domain.parse_quantity(length, "m", "--length") if not (imperial and _bare(length)) else float(length) * domain.FT
        if altitude is not None:
            if any(x is not None for x in (rho, mu, temperature)):
                raise _clash()
            alt = domain.parse_quantity(altitude, "m", "--altitude") if not (imperial and _bare(altitude)) else float(altitude) * domain.FT
            atmosphere = domain.isa(alt)
            fluid = (atmosphere["density_kg_m3"], atmosphere["dynamic_viscosity_pa_s"], atmosphere["temperature_k"])
        elif None in (rho, mu, temperature):
            raise _need()
        else:
            temp = domain.parse_quantity(temperature, "K", "--temperature")
            fluid = (domain.parse_quantity(rho, "kg/m^3", "--rho"), domain.parse_quantity(mu, "Pa*s", "--mu"), temp)
        free_path = domain.parse_quantity(mean_free_path, "m", "--mean-free-path") if mean_free_path else None
        return domain.nondim(velocity=v, length=ell, rho=fluid[0], mu=fluid[1], temperature=fluid[2], mean_free_path=free_path)

    data = _science(run)
    if current_output_mode() == "json":
        emit_json(None, "aero nondim", data=data)
        return
    click.echo(f"Reynolds  {data['reynolds']:.6g}\nMach      {data['mach']:.6g}\nq         {data['dynamic_pressure_pa']:.6g} Pa")
    if "knudsen" in data:
        click.echo(f"Knudsen   {data['knudsen']:.6g}")


def _bare(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def _clash():
    from .sci.formats import SciError

    return SciError("give either --altitude, or --rho with --mu and --temperature, not both")


def _need():
    from .sci.formats import SciError

    return SciError("give --altitude, or all of --rho, --mu and --temperature")


@aero.command("sim")
@click.argument("case", type=click.Path(exists=True))
@click.option("--solver", type=click.Choice(["auto", "openfoam", "su2", "cgns", "fmu"]), default="auto", show_default=True)
@click.option("--converged-below", type=float, default=1e-5, show_default=True, help="Residual threshold for sim.converged.")
@click.option("--commit", "commit_it", is_flag=True, help="Commit the case and its summary with sim.* metrics (the case must be inside the repo).")
@click.option("--tag", "extra_tag", default=None, help="Extra tag on the commit.")
def aero_sim(case: str, solver: str, converged_below: float, commit_it: bool, extra_tag: str | None) -> None:
    """Index a simulation case: solver, mesh, boundary conditions and residuals, written to .av-sim.json."""
    from .domains import aero as domain

    path = Path(case).resolve()
    chosen = domain.detect_solver(path) if solver == "auto" else solver
    if chosen is None:
        fail(None, "validation", f"cannot tell the solver of {case}: expected system/controlDict (OpenFOAM), a SU2 .cfg, "
                                  "a .cgns or .fmu file; pass --solver")
    summary = _science(lambda: domain.summarise_case(path, chosen, converged_below=converged_below))
    summary_path = (path / ".av-sim.json") if path.is_dir() else path.with_name(path.name + ".av-sim.json")
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8", newline="\n")
    summary["summary_file"] = str(summary_path)
    metrics = domain.sim_metrics(summary)
    summary["metrics"] = metrics
    if commit_it:
        repo_root = ensure_repo()
        try:
            rels = [str(p.relative_to(repo_root.resolve())).replace(os.sep, "/") for p in (path, summary_path)]
        except ValueError:
            fail(None, "validation", "--commit needs the case inside the repository")
        tags = tuple(t for t in (f"sim:{chosen}", extra_tag) if t)
        summary["committed"] = commit_scoped_paths(repo_root, rels, f"simulation case {path.name} ({chosen})", tags=tags,
                                                   metrics=metrics, result_sink=lambda _result: None)
    if current_output_mode() == "json":
        emit_json(None, "aero sim", data=summary)
        return
    click.secho(f"{path.name}: {chosen}, {len(summary.get('residuals') or {})} residual field(s), "
                f"{'converged' if summary['converged'] else 'not converged'} (<= {converged_below:g})", bold=True)
    for name, value in (summary.get("residuals") or {}).items():
        click.echo(f"  {name:<18} {value:.3e}")
    if commit_it:
        click.secho("Committed " + (summary["committed"][:7] if summary["committed"] else "(nothing changed)"), fg="green")
