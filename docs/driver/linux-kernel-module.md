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
