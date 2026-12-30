# Performance

No speed claim is made until a recorded benchmark shows it. The benchmark record for the Driver is kept in
`development/BENCHMARKS-driver.md` with the machine it was measured on. `av driver hardware --tune` measures your own machine
and records which implementation it chose and why.

Reads of a mounted folder are answered by the [compiled core](../architecture.md#compiled-core) where it was built. A large
file that is read from its start more than once is fetched whole, in parallel ranges.
