#!/bin/sh
# Inside a Debian or Ubuntu container with the module's folder at /kmod (read only): builds it for that distribution's
# kernel, boots the kernel in QEMU and runs avfs_test.c as init. Usage: run.sh [soak seconds]
# Another module with the same interface: AVFS_SRC=its source folder, AVFS_MODULE=its name, AVFS_TEST=a further test.
# Another kernel (coverage.sh builds one): AVFS_KDIR=its built source tree, AVFS_IMAGE=its bzImage.
set -eu
seconds=${1:-20}
source=${AVFS_SRC:-/kmod/src}
module_name=${AVFS_MODULE:-avfs_lite}
if [ -n "${AVFS_KDIR:-}" ]; then
	version=$(make -s -C "$AVFS_KDIR" kernelrelease)
	image=$AVFS_IMAGE
	memory=4096
elif command -v dnf >/dev/null; then
	# Fedora's debug kernel is built with KASAN and lockdep
	dnf install -y -q kernel-debug-core kernel-debug-modules-core kernel-debug-devel make gcc glibc-static qemu-system-x86-core cpio e2fsprogs kmod zstd xz >/dev/null 2>&1
	version=$(ls /lib/modules | grep debug | sort -V | tail -1)
	image=/lib/modules/$version/vmlinuz
	memory=4096
else
	export DEBIAN_FRONTEND=noninteractive
	apt-get update -qq >/dev/null
	if grep -q '^ID=ubuntu' /etc/os-release; then packages="linux-image-generic linux-headers-generic"
	else packages="linux-image-amd64 linux-headers-amd64"; fi
	apt-get install -y -qq --no-install-recommends $packages make gcc libc6-dev qemu-system-x86 cpio e2fsprogs kmod zstd xz-utils >/dev/null 2>&1
	version=$(ls /lib/modules | sort -V | tail -1)
	image=/boot/vmlinuz-$version
	memory=2048
fi
work=$(mktemp -d)
cp -r /kmod/tests "$work/"
cp -r "$source" "$work/src"
kdir=${AVFS_KDIR:-/lib/modules/$version/build}
[ -z "${AVFS_GCOV:-}" ] || echo "GCOV_PROFILE := y" >> "$work/src/Makefile"
make -s -C "$kdir" M="$work/src" modules >/dev/null
gcc -O2 -Wall -Wextra -Werror -static -pthread -I"$work/src" -DAVFS_MODULE="\"$module_name\"" "$work/tests/vm/avfs_test.c" -o "$work/init"
root="$work/root"
mkdir -p "$root/proc" "$root/dev" "$root/tmp" "$root/mnt" "$root/mnt2" "$root/disk" "$root/mod"
cp "$work/init" "$root/init"
cp "$work/src/$module_name.ko" "$root/avfs_lite.ko"
if [ -n "${AVFS_TEST:-}" ]; then # runs after the common suite
	gcc -O2 -Wall -Wextra -Werror -static -pthread -I"$work/src" "$AVFS_TEST" -o "$root/extra"
fi
truncate -s 64M "$work/disk.img"
mkfs.ext4 -q -F -b 4096 -O verity "$work/disk.img"
# ext4 and the virtio disk may be modules: a small first stage loads them before the test
cat > "$work/loader.c" <<'LOADER'
#include <fcntl.h>
#include <stdio.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <string.h>
#include <sys/mount.h>
int main(void)
{
	FILE *list = fopen("/mod/list", "r");
	char name[256];

	while (list && fgets(name, sizeof(name), list)) {
		name[strcspn(name, "\n")] = 0;
		int fd = open(name, O_RDONLY);
		if (fd >= 0) {
			syscall(SYS_finit_module, fd, "", 0);
			close(fd);
		}
	}
	execl("/test", "/init", (char *)0);
	return 1;
}
LOADER
gcc -O2 -static "$work/loader.c" -o "$root/init"
cp "$work/init" "$root/test"
: > "$root/mod/list"
n=0
for module in virtio_pci virtio_blk ext4; do
	modprobe -S $version --show-depends $module 2>/dev/null | awk '$1=="insmod"{print $2}' | while read -r path; do
		base=$(basename "$path"); base=${base%.zst}; base=${base%.xz}
		if [ ! -f "$root/mod/$base" ]; then
			case "$path" in *.zst) zstd -dqc "$path" > "$root/mod/$base";; *.xz) xz -dc "$path" > "$root/mod/$base";; *) cp "$path" "$root/mod/$base";; esac
			echo "/mod/$base" >> "$root/mod/list"
		fi
	done
done
(cd "$root" && find . | cpio -o -H newc --quiet) > "$work/initrd"
accel=tcg; [ -w /dev/kvm ] && accel=kvm
echo "kernel $version, accel $accel"
for config in "${AVFS_KDIR:-/nothing}/.config" "/lib/modules/$version/config" "/boot/config-$version"; do
	[ -f "$config" ] && grep -E "^CONFIG_(KASAN|LOCKDEP|PROVE_LOCKING|DEBUG_ATOMIC_SLEEP)=y" "$config" | tr '\n' ' ' && echo && break
done
limit=$((seconds + 1500))
[ -z "${AVFS_TEST:-}" ] || limit=$((limit + ${AVFS_FUZZ:-$seconds})) # the further test soaks too
timeout $limit qemu-system-x86_64 -accel $accel -cpu max -smp 4 -m $memory -nographic -no-reboot \
	-kernel "$image" -initrd "$work/initrd" -drive file="$work/disk.img",format=raw,if=virtio \
	-append "console=ttyS0 panic=-1 loglevel=4 avfs.seconds=$seconds${AVFS_FUZZ:+ avfs.fuzz=$AVFS_FUZZ}${AVFS_GCOV:+ avfs.gcov=1}" 2>&1 | tee "$work/console" | grep -aE "AVFS|BUG|Oops|WARNING|Call Trace|panic|KASAN|possible circular|unable to handle" || true
grep -aq "AVFS: PASS" "$work/console"
if [ -n "${AVFS_GCOV:-}" ]; then # the counters come out over the console as hexadecimal, one file between two markers
	sed -n 's/\r$//; s/^GCDA //p' "$work/console" | tr -d '\n' | python3 -c 'import sys; sys.stdout.buffer.write(bytes.fromhex(sys.stdin.read()))' > "$work/src/$module_name.gcda"
	gcovr -r "$work/src" --object-directory "$work/src" --filter "$work/src/" --txt \
		--gcov-ignore-errors=source_not_found --gcov-ignore-errors=no_working_dir_found --print-summary ${AVFS_GCOV_OUT:+--json "$AVFS_GCOV_OUT"} "$work/src"
fi
# warnings about the CPU the virtual machine was given are not the module's
! grep -avE "RETBleed|Spectre|mitigation" "$work/console" | grep -aqE "BUG:|Oops|WARNING: |Kernel panic|KASAN|possible circular locking|possible recursive locking"
