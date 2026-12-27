# aether-vault-kmod: `avfs_lite`

An optional Linux kernel module for AV Driver. It does one thing: files that are already complete and verified are read
by the kernel straight from their local copy, without a detour through user space. Every mount works without it.

**Licence:** GPL-2.0-only (this folder only; see `LICENSING.md`). It is not part of any Python package. Because the
project plans to replace it with another module later, outside contributions to this folder are not accepted without a
contributor agreement.

## Use

```bash
sudo apt install dkms linux-headers-$(uname -r)     # or your distribution's equivalent
sudo av driver kernel install                        # from a source checkout, or --source PATH_TO_THIS_FOLDER
av fs mount ./model --repo . --ref v1 --adapter kernel
sudo av driver kernel remove
```

Mounting needs the right to mount (root, or `CAP_SYS_ADMIN`, as in a container runtime or the CSI node plugin). All
files are downloaded and checked before the folder appears, and it is read-only.

## What it does and does not do

| Does | Does not |
|---|---|
| A read-only file system `avfs_lite` in memory, filled by ioctls on its root | Network, parsing of remote data, policy |
| Reads, mappings and splices go to the backing copy | Caching of its own (the pages are the copy's) |
| While a copy is in a tree nobody can open it for writing (`ETXTBSY`) | Change or delete the copy |
| Requires fs-verity on the copy when asked (the Driver asks wherever the file system has it) | Accept a copy on another layered file system |
| Readable by the mount's owner only, unless mounted `shared` | |

## Interface (`src/avfs_uapi.h`, version 1)

`mount -t avfs_lite -o uid=N[,shared] none DIR`, then on `DIR` as that user: `AVFS_IOC_ADD` (relative path, read-only
descriptor of the copy, size, time) for each file, then `AVFS_IOC_SEAL`. Unmounting releases every copy.

## Tests

`tests/vm/run.sh` inside a Debian or Ubuntu container builds the module for that distribution's kernel, boots it in QEMU
and runs `avfs_test.c`: 1,000 load and unload cycles, every refusal, reads, mappings, fs-verity, and a soak with six
readers while trees are mounted and unmounted. The path checks in `avfs_rules.h` are also compiled in user space and
compared with the Lean model (`tests/driver/kernel/`).

```bash
docker run --rm -v "$PWD:/kmod:ro" debian:trixie sh /kmod/tests/vm/run.sh 30      # the argument: soak seconds
```
