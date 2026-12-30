# Linux kernel module (optional)

`avfs_lite` lets the kernel read finished, verified files straight from their local copy. Everything works without it.

```bash
av driver enable kernel
av driver kernel status
av driver kernel install     # shows the steps, asks, builds with DKMS
av fs mount ./m --repo . --ref v1 --adapter kernel
```

Read-only, complete versions only; the mount needs root or the mount capability. It is GPL-2.0 (the rest of Aether-Vault is
not) and lives in `packaging/aether-vault-kmod/`. It is tested in virtual machines, including a debug kernel with KASAN and
lock checking; no speed claim is made. Linux already has FUSE passthrough and EROFS/composefs for related jobs: passthrough
needs privileges a desktop user lacks, and composefs needs an image built per version. The module hands over files at run
time instead, at the price of one more piece of kernel code to maintain.

## Interface

Source: `packaging/aether-vault-kmod/src/avfs_uapi.h`, version **1** (`AVFS_ABI_VERSION`). A new field or a new meaning is a new
version; the module answers only its own.

### Mounting

`mount -t avfs_lite -o uid=UID[,shared] none FOLDER`. `uid` names who may add files (default: who mounts); `shared` lets
other users read. The mount is read-only and ignores set-user-id and device files.

### Ioctls

All on a folder of the mounted tree (ioctl type `0xA7`).

| Name | Number | Argument | Does |
|---|---|---|---|
| `AVFS_IOC_VERSION` | 1 | `__u32 *` | Returns the interface version; anyone may ask |
| `AVFS_IOC_ADD` | 2 | `struct avfs_add *` | Puts one file into the tree |
| `AVFS_IOC_SEAL` | 3 | none | Nothing is added after this |

`ADD` and `SEAL` are refused with `EPERM` to anyone but the mount's `uid`.

### `struct avfs_add`

| Field | Type | Meaning |
|---|---|---|
| `version` | `__u32` | `AVFS_ABI_VERSION` |
| `flags` | `__u32` | `AVFS_ADD_VERITY` (1): only a file the file system keeps unchangeable (fs-verity) |
| `backing_fd` | `__s32` | The verified copy, open for reading only |
| `path_len` | `__u32` | Length of `path` |
| `path` | `__u64` | Pointer to the relative path, not terminated |
| `size` | `__u64` | What the file must be |
| `mtime` | `__s64` | Seconds, shown for the file and its new folders |

A path is relative names joined by `/`: no empty name, no `.` or `..`, no zero byte, each name at most 255 bytes and the whole
at most 4095. Missing folders are made. The module holds the backing file open and denies writing to it until the unmount.

### Errors of `ADD`

| Error | When |
|---|---|
| `EPERM` | The caller is not the mount's `uid` |
| `EFAULT` | The argument or the path cannot be read |
| `EINVAL` | Unknown version or flag, a path that is not accepted, or a backing file that is not a readable regular file of `size` bytes open for reading only |
| `ENAMETOOLONG` | `path_len` is 0 or over 4095 |
| `EBADF` | `backing_fd` is not open |
| `ELOOP` | The backing file is on a layered file system (overlayfs, another `avfs_lite`) |
| `ENOKEY` | `AVFS_ADD_VERITY` and the file has no fs-verity |
| `ETXTBSY` | Somebody has the backing file open for writing |
| `EEXIST` | The path is taken, by a file or by a folder |
| `EROFS` | The tree is sealed |
| `ENOMEM` | No memory |

`ENOTTY` answers any other ioctl. Files open read-only (`EROFS` otherwise), refuse direct I/O (`EINVAL`) and a shared
writable mapping (`EPERM`); mapping a copy whose file system cannot map gives `ENODEV`.

