# Math tutorial

!!! info "AV Main"
    This guide needs AV Main (`pip install aether-vault` or `av edition --set main`).

Two tools for formal and symbolic work. They also run as eval adapters (`--adapter`), so a scorer can call them with
JSON on standard input.

## Are two expressions the same?

```bash
av math sympy "sin(x)**2 + cos(x)**2" "1"
av math sympy --file examples/math/identities.jsonl
```

Each pair is decided by `simplify` where it can, and otherwise by seeded numeric sampling. A pair that differs comes back
with a counterexample (`x = 2.9`, difference 5.8 for the third pair in the example file). `--assume positive` applies an
assumption to every symbol, and `--timeout` bounds the time per pair. The score of a file is the share that are equivalent.

## Inventory a Lean 4 project

```bash
av math lean examples/math --no-build
av math lean examples/math --diff HEAD~1
```

Counts theorems, definitions, axioms and `sorry`/`admit` per file, and with a toolchain installed runs `lake build`.
`--diff REF` compares theorem by theorem against a committed version, which is how a loop notices that a proof was
quietly replaced by `sorry`.
