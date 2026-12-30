#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Inside a Debian trixie container with the module's folder at /kmod (read only): builds a kernel with line counters, KCOV,
# KASAN and lock checking, runs the module's tests and the fuzzer in it and reports the lines reached.
# Usage: coverage.sh [soak and fuzz seconds]
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends linux-source make gcc libc6-dev flex bison bc libssl-dev libelf-dev \
	qemu-system-x86 cpio e2fsprogs kmod zstd xz-utils gcovr python3 >/dev/null 2>&1
if [ -n "${CCACHE_DIR:-}" ]; then
	apt-get install -y -qq --no-install-recommends ccache >/dev/null 2>&1
	export PATH="/usr/lib/ccache:$PATH" KBUILD_BUILD_TIMESTAMP=1970-01-01
	ccache -M 1G >/dev/null
fi
# a /build kept from an earlier run (a volume) is not built again
mkdir -p /build
ls -d /build/linux-source-* >/dev/null 2>&1 || tar -C /build -xf /usr/src/linux-source-*.tar.xz
kdir=$(echo /build/linux-source-*)
make -s -C "$kdir" defconfig kvm_guest.config >/dev/null
for option in DEBUG_FS GCOV_KERNEL KCOV KASAN PROVE_LOCKING DEBUG_ATOMIC_SLEEP FS_VERITY EXT4_FS VIRTIO_BLK MODULES MODULE_UNLOAD; do
	"$kdir/scripts/config" --file "$kdir/.config" -e "$option"
done
make -s -C "$kdir" olddefconfig >/dev/null
for option in GCOV_KERNEL KCOV KASAN PROVE_LOCKING; do grep -q "^CONFIG_$option=y" "$kdir/.config"; done
make -s -C "$kdir" -j"$(nproc)" bzImage modules >/dev/null
[ -z "${CCACHE_DIR:-}" ] || ccache -s
AVFS_KDIR=$kdir AVFS_IMAGE=$kdir/arch/x86/boot/bzImage AVFS_GCOV=1 AVFS_TEST=/kmod/tests/fuzz/ioctl_fuzz.c \
	sh /kmod/tests/vm/run.sh "${1:-60}"
