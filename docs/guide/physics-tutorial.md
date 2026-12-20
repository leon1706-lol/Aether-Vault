# Physics tutorial

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

Three checks for a surrogate model or a simulation result: how close it is to a reference, whether it obeys its
invariants, and whether its uncertainty is honest. The inputs below are in `examples/physics/` (synthetic: the exact
solution of the 1-D heat equation, a noisy surrogate of it, and a 16-member ensemble).

## Validate against a reference

```bash
av physics validate --pred examples/physics/pred.npz --ref examples/physics/ref.npz --fields u --mask valid --norm all
```

The report has `l2`, `linf`, `rel_l2` and `rmse` over the 155 masked points; the surrogate is at a relative L2 error of
0.36%. `--rtol`/`--atol` decide `allclose`, and `--mask` names a boolean array in the reference that selects the points
that count (here the interior of the domain).

## Check invariants

```bash
av physics check examples/physics/pred.npz --spec examples/physics/spec.yaml
```

The spec lists rules (`finite`, `positive`, `bounds`, `monotone`, `sum`, `residual`); a failed rule exits 15. The test
suite breaks the field on purpose and checks that exit code.

## Score the uncertainty

```bash
av physics uq --samples examples/physics/ensemble.npz --truth examples/physics/truth.npz --level 0.9
```

Reports interval coverage and mean width at the chosen level, the ensemble CRPS, and calibration points. A coverage far
from the nominal level means the ensemble is over- or under-confident.

## Record it

Add `--record` to any of the three and the numbers are committed as `physics.<field>.<norm>` metrics, so a policy can
refuse a promotion when the error grows:

```bash
av physics validate --pred pred.npz --ref ref.npz --fields u --record
av policy set main physics.u.rel_l2 "<" --threshold 0.01
```
