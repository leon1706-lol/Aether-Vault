# Testing

`pytest tests/driver` (filesystem tests run where a driver is installed; `tests/driver/writeback` runs alone, it uses a database), `av test --formal` for the Lean cases,
`python scripts/mutation_check.py` for the rules. Kernel modules are tested in virtual machines
(`packaging/aether-vault-kmod/tests/vm/run.sh`). Never load the Windows filter on a computer you work on.

Both cores are tested: `AV_DRIVER_CORE=native` and `python`, in CI on Linux, Windows and macOS. A native build without
`AV_DRIVER_CORE=python` in the environment uses the compiled core; rebuild it after editing `native/src` with
`pip install -e packaging/aether-vault-driver --no-build-isolation --no-deps`.
