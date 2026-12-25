# Memory nodes, cache groups and core kinds

`av driver hardware` shows which cores share a large cache, the memory nodes, the small (efficiency) cores and a container's
processor limit. A container's memory limit also caps the memory the Driver counts on. What cannot be read is treated as unknown.

`av driver configure --set cpu.affinity=true` keeps the transfer threads on one cache group (never the one with a large 3D cache, which is left to your programs),
and on processors with two
kinds of core puts background work on the small ones. Off by default: the scheduler of the system is usually good enough, and
no gain is claimed until a benchmark shows one. On Linux the readers for a graphics card run next to it.
