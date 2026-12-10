# Testing

Every kind of test the project has, and how to run it.

| Kind | What it checks | Run |
|---|---|---|
| Unit and integration | CLI, SDK, server, plugins, C++ core | `av test` or `pytest tests/ -q` |
| Live server | the registry over HTTP and its database | `pytest tests/test_server.py` (stack up) |
| Contract | envelopes, schemas, exit codes, no human text in JSON mode | `pytest tests/test_contract_matrix.py` |
| Property | invariants over generated inputs (hypothesis) | `av test --properties` |
| Fuzz | parsers and guards on arbitrary bytes | `python fuzz/run_fuzz.py --list`, `tests/test_fuzz_targets.py` |
| Mutation and boundary | the tests notice a changed operator | `python scripts/mutation_check.py --out report.json` |
| Formal differential | real Python and C++ against the Lean models | `av test --formal` |
| Sanitizers | the C++ core under ASan, UBSan, TSan | CI job `cpp-sanitizers` |
| Memory and performance | RSS budgets, benchmarks vs Git LFS, DVC, MLflow | `av test --lowmem`, `av benchmark` |
| Web UI | Vitest unit tests, Playwright end to end | `cd webui && npm test` |
| Drills | chaos, high availability, disaster recovery, rollback | `scripts/*_drill.*` |
| Repo guards | links, facts, module-has-test, verification matrix, CI map | `av test --meta` |
| Clean checkout | tests that depend on ignored files | `scripts/clean_checkout_test.ps1` |

## `av test` options

```bash
av test                       # the full suite; also resyncs the README test counts
av test -k merge              # a subset (never touches the README counts)
av test --impacted            # tests that import modules changed since HEAD
av test --formal              # differential + drift + no-sorry + inventory
av test --meta                # the repo guards
av test --properties          # the property tests
av test --where merge         # which test files cover a module
av test --repeat 5 tests/test_x.py   # flake finder
av test --slowest             # the slowest tests of the last run
```

Hypothesis runs under profile `dev` locally and `ci` in CI (`HYPOTHESIS_PROFILE`). The whole map of CI jobs, formal targets, fuzz
targets and drills is in `development/verification.md`.
