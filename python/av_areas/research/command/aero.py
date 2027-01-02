"""av aero (V1.8.0): atmosphere and flow numbers, and indexing of CFD / system-simulation cases as
versioned artifacts (OpenFOAM, SU2, CGNS, FMU)."""
from pathlib import Path

import click

from av_cli import frame, output
from av_cli.core import ensure_repo

from .. import area, contracts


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
    data = frame.run(area.ISA, contracts.IsaAtmosphere(altitude, unit, geopotential, delta_t))
    if output.finish("aero isa", data):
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
    data = frame.run(area.NONDIM, contracts.FlowNumbers(velocity, length, altitude, rho, mu, temperature,
                                                        mean_free_path, unit_system))
    if output.finish("aero nondim", data):
        return
    click.echo(f"Reynolds  {data['reynolds']:.6g}\nMach      {data['mach']:.6g}\nq         {data['dynamic_pressure_pa']:.6g} Pa")
    if "knudsen" in data:
        click.echo(f"Knudsen   {data['knudsen']:.6g}")


@aero.command("sim")
@click.argument("case", type=click.Path(exists=True))
@click.option("--solver", type=click.Choice(["auto", "openfoam", "su2", "cgns", "fmu"]), default="auto", show_default=True)
@click.option("--converged-below", type=float, default=1e-5, show_default=True, help="Residual threshold for sim.converged.")
@click.option("--commit", "commit_it", is_flag=True, help="Commit the case and its summary with sim.* metrics (the case must be inside the repo).")
@click.option("--tag", "extra_tag", default=None, help="Extra tag on the commit.")
def aero_sim(case: str, solver: str, converged_below: float, commit_it: bool, extra_tag: str | None) -> None:
    """Index a simulation case: solver, mesh, boundary conditions and residuals, written to .av-sim.json."""
    request = contracts.IndexSimulation(case, solver, converged_below, commit_it, extra_tag)
    summary = frame.run(area.INDEX_SIMULATION, request, repo=ensure_repo)
    if output.finish("aero sim", summary):
        return
    click.secho(f"{Path(case).resolve().name}: {summary['solver']}, {len(summary.get('residuals') or {})} residual field(s), "
                f"{'converged' if summary['converged'] else 'not converged'} (<= {converged_below:g})", bold=True)
    for name, value in (summary.get("residuals") or {}).items():
        click.echo(f"  {name:<18} {value:.3e}")
    if commit_it:
        click.secho("Committed " + (summary["committed"][:7] if summary["committed"] else "(nothing changed)"), fg="green")
