# Testing

`pytest tests/driver` (filesystem tests run where a driver is installed), `av test --formal` for the Lean cases,
`python scripts/mutation_check.py` for the rules. Kernel modules are tested in virtual machines
(`packaging/aether-vault-kmod/tests/vm/run.sh`). Never load the Windows filter on a computer you work on.
