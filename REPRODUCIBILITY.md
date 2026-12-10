# Reproducibility

How to reproduce every number this repository publishes. Commands assume a checkout with `pip install -e .[dev,sci]`.

| Published number | Where it appears | Reproduce | Environment |
|---|---|---|---|
| Test counts and file counts | README, `tests/README.md`, the tests badge | `av test` (full, no selection flag), or `pytest tests/ -q` | Python 3.10-3.14; the stack-free suite needs no Docker, the live-server tests skip without one |
| Coverage | coverage badge, `/coverage/` on the site | `pytest tests/ --cov=python --cov-report=json` | the `test-linux` job on Python 3.14 is the source of truth |
| Benchmarks vs Git LFS, DVC, MLflow | README table, `development/BENCHMARKS.md` | `av benchmark --markdown development/BENCHMARKS.md` | `.github/workflows/benchmarks.yml` captures weekly on a fixed runner; local numbers differ by machine |
| Formal specs and theorems | status block, `formal/README.md` | `av prove`, then `av prove --regen-cases` | Lean 4 + Mathlib pinned in `formal/lean-toolchain` and `lake-manifest.json` |
| Formal test cases | `tests/formal_cases/*.json` | `av prove --regen-cases`; `av test --formal` fails if a case file drifts from its spec | any machine with the toolchain |
| Mutation kill rate | `development/mutation-baseline.json` | `python scripts/mutation_check.py --out report.json` (seed 190) | deterministic for a given source tree |
| Fuzz results | `fuzz/README.md` | `python fuzz/run_fuzz.py TARGET --seconds 120` | Atheris on Linux; seed corpora in `fuzz/corpus/` |
| Memory envelope | `development/MEMORY.md` | `python scripts/rss_scoreboard.py` | the dev box is 3.9 GB; budgets are per scenario |
| Computed facts in docs | status block, docs pages | `python scripts/docs_facts.py` (check) / `--write` | none |
| Generated reference pages | `docs/reference/`, `docs/testing/formal.md` | `python scripts/build_docs.py` (write) / `--check` | none |

## Pinned inputs

- Python dependencies: `requirements/*.txt` and the extras in `pyproject.toml`.
- GitHub Actions: pinned by commit SHA with a version comment (`tests/test_ci_policy.py` enforces it).
- Container images: tags in the compose files; the release workflow attests the digest it publishes.

## What is not reproducible bit for bit

Wall-clock benchmark figures and RSS measurements depend on the machine; they are reproduced as ratios and budgets, not exact values.
