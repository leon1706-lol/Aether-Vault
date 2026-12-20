# Aerospace tutorial

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

`av aero` answers the small numeric questions that come up around a flow-simulation or surrogate project, and indexes
the simulation cases themselves. Needs no extra for `isa` and `nondim`; `av aero sim` reads solver output.

## The standard atmosphere

```bash
av aero isa 11000 --geopotential
av --output json aero isa 35000 --unit ft
av aero isa 5000 --delta-t 15
```

`isa` follows ISA 1976 from -5 km to 86 km. At 11 km geopotential it returns 216.65 K, 22 632 Pa and 0.3639 kg/m3, the
values in the published table, and `tests/test_domain_examples.py` checks exactly that. `--delta-t` shifts the
temperature for a non-standard day.

## Reynolds, Mach and dynamic pressure

```bash
av aero nondim --velocity 250 --length 3 --altitude 10000
av aero nondim --velocity "250 kt" --length "10 ft" --altitude "35000"
```

At 250 m/s over a 3 m chord at 10 km: Mach 0.835, Reynolds 2.13e7, dynamic pressure 12.9 kPa. Give `--rho`, `--mu` and
`--temperature` instead of `--altitude` for a flow that is not air at altitude, and `--mean-free-path` to add the
Knudsen number.

## Indexing a simulation case

```bash
av aero sim path/to/case --converged-below 1e-5
av aero sim path/to/case --commit --tag baseline
```

`sim` finds the solver (OpenFOAM, SU2, CGNS or FMU), records mesh, boundary conditions and final residuals in
`.av-sim.json`, and sets `sim.converged`. With `--commit` the case and its summary become one commit carrying `sim.*`
metrics, which a policy can gate on like any other metric.
