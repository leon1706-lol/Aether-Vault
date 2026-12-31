#!/bin/sh
# Inside a Debian container with the whole source checkout at /src (read only): makes the container's own file system the
# root of a test machine, loads the module there and runs adapter_test.py with the real AV Driver.
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends linux-image-amd64 linux-headers-amd64 make gcc g++ libc6-dev qemu-system-x86 \
	e2fsprogs kmod zstd xz-utils python3 python3-venv python3-dev fuse3 libfuse3-dev >/dev/null 2>&1
version=$(ls /lib/modules | sort -V | tail -1)
work=$(mktemp -d)
src=/opt/src  # stays in the test machine, where the editable installs point
mkdir -p "$src"
cp -r /src/python /src/src /src/setup.py /src/pyproject.toml /src/packaging /src/README.md /src/LICENSE "$src/"
python3 -m venv /opt/av
/opt/av/bin/pip install -q --require-hashes -r /src/requirements/ci/build.txt -r /src/requirements/ci/kmod.txt >/dev/null
SETUPTOOLS_SCM_PRETEND_VERSION=1.16.0.dev0 /opt/av/bin/pip install -q --no-deps --no-build-isolation \
	-e "$src/packaging/aether-vault-plugin-sdk" -e "$src" >/dev/null
make -s -C /lib/modules/$version/build M="$src/packaging/aether-vault-kmod/src" modules >/dev/null
cp "$src/packaging/aether-vault-kmod/src/avfs_lite.ko" /opt/avfs_lite.ko
cp "$src/packaging/aether-vault-kmod/tests/vm/adapter_test.py" /opt/adapter_test.py
cp -r "$src/packaging/aether-vault-driver/av_driver" /opt/av/lib/python3*/site-packages/
[ "${AVFS_SPEED_RUNS:-0}" != 0 ] || /opt/av/bin/pip uninstall -q -y mfusepy  # only the speed comparison also mounts through FUSE
cat > /opt/init.sh <<INIT
#!/bin/sh
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev 2>/dev/null
mount -t tmpfs -o size=1g tmpfs /tmp
export HOME=/tmp AV_DRIVER_HOME=/var/lib/avdriver AV_NO_DAEMON=1 PYTHONDONTWRITEBYTECODE=1 AVFS_SPEED_RUNS=${AVFS_SPEED_RUNS:-0}
/sbin/modprobe fuse
/sbin/insmod /opt/avfs_lite.ko
/opt/av/bin/python /opt/adapter_test.py || echo "AVFS: FAIL adapter"
/sbin/rmmod avfs_lite && echo "AVFS: unloaded"
sync
echo o > /proc/sysrq-trigger
# the disk goes away while the machine powers off: starting a program (sleep) then would fail and panic it
while :; do :; done
INIT
chmod +x /opt/init.sh
# the root image: this container's files
tar -C / --one-file-system --exclude=./proc --exclude=./sys --exclude=./dev --exclude=./src --exclude=./tmp --exclude=./boot -cf "$work/root.tar" .
mkdir -p "$work/root" && tar -C "$work/root" -xf "$work/root.tar" && rm "$work/root.tar"
mkdir -p "$work/root/proc" "$work/root/sys" "$work/root/dev" "$work/root/tmp"
mkfs.ext4 -q -F -b 4096 -O verity -d "$work/root" "$work/disk.img" 4G
cat > "$work/loader.c" <<'LOADER'
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/syscall.h>
#include <unistd.h>
int main(void)
{
	FILE *list = fopen("/mod/list", "r");
	char name[256];

	mount("dev", "/dev", "devtmpfs", 0, NULL);
	while (list && fgets(name, sizeof(name), list)) {
		name[strcspn(name, "\n")] = 0;
		int fd = open(name, O_RDONLY);
		if (fd >= 0) {
			syscall(SYS_finit_module, fd, "", 0);
			close(fd);
		}
	}
	sleep(1);
	if (mount("/dev/vda", "/new", "ext4", 0, NULL) || chdir("/new") || mount(".", "/", NULL, MS_MOVE, NULL) || chroot(".")) {
		perror("AVFS: FAIL root");
		return 1;
	}
	execl("/opt/init.sh", "/opt/init.sh", (char *)0);
	perror("AVFS: FAIL init");
	return 1;
}
LOADER
mkdir -p "$work/initramfs/mod" "$work/initramfs/dev" "$work/initramfs/new"
gcc -O2 -static "$work/loader.c" -o "$work/initramfs/init"
: > "$work/initramfs/mod/list"
for module in virtio_pci virtio_blk ext4; do
	modprobe -S $version --show-depends $module 2>/dev/null | awk '$1=="insmod"{print $2}' | while read -r path; do
		base=$(basename "$path"); base=${base%.zst}; base=${base%.xz}
		if [ ! -f "$work/initramfs/mod/$base" ]; then
			case "$path" in *.zst) zstd -dqc "$path" > "$work/initramfs/mod/$base";; *.xz) xz -dc "$path" > "$work/initramfs/mod/$base";; *) cp "$path" "$work/initramfs/mod/$base";; esac
			echo "/mod/$base" >> "$work/initramfs/mod/list"
		fi
	done
done
apt-get install -y -qq --no-install-recommends cpio >/dev/null 2>&1
(cd "$work/initramfs" && find . | cpio -o -H newc --quiet) > "$work/initrd"
accel=tcg; [ -w /dev/kvm ] && accel=kvm
echo "kernel $version, accel $accel"
timeout 1800 qemu-system-x86_64 -accel $accel -cpu max -smp 4 -m 3072 -nographic -no-reboot \
	-kernel "/boot/vmlinuz-$version" -initrd "$work/initrd" -drive file="$work/disk.img",format=raw,if=virtio \
	-append "console=ttyS0 panic=-1 loglevel=4" 2>&1 | tee "$work/console" | grep -aE "AVFS|Error|error|Traceback|File \"|BUG|Oops|WARNING|panic" || true
[ -z "${AVFS_CONSOLE:-}" ] || cp "$work/console" "$AVFS_CONSOLE"
grep -aq "AVFS: PASS" "$work/console" # one command a line: `set -e` ignores a failure left of `&&`
grep -aq "AVFS: unloaded" "$work/console"
! grep -avE "RETBleed|Spectre|mitigation" "$work/console" | grep -aqE "BUG:|Oops|WARNING: |Kernel panic"
