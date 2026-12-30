/* SPDX-License-Identifier: GPL-2.0-only */
/* A coverage-guided fuzzer of the module's ioctls, run inside the test machine after the common suite
 * (`AVFS_TEST=/kmod/tests/fuzz/ioctl_fuzz.c tests/vm/run.sh SECONDS`). Every input is one ioctl on a mounted tree; an input
 * that reaches kernel code no earlier one reached is kept and changed further. The kernel's KCOV says what was reached;
 * without it the inputs are only random, and the program says so. KASAN and lockdep reports fail the run (run.sh). */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/kcov.h>
#include <linux/types.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/fsuid.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "avfs_uapi.h"

#define COVER_SIZE (1u << 18)
#define MAP_SIZE (1u << 20) /* one bit per seen program counter, by hash */
#define CORPUS 4096
#define PATH_ROOM 4200
#define MOUNT "/fuzzmnt"
#define BACKINGS 8

struct input {
	unsigned long command;
	struct avfs_add add;
	char path[PATH_ROOM];
	unsigned backing; /* which of the prepared descriptors, or past them: a number nobody opened */
	unsigned pointer; /* 0 the path, 1 nothing, 2 an unmapped address, 3 a kernel address */
	unsigned argument; /* 0 the structure, 1 nothing, 2 an unmapped address */
	unsigned stranger; /* asked by another user */
};

static struct input corpus[CORPUS];
static unsigned kept;
static unsigned char seen[MAP_SIZE / 8];
static unsigned long *cover;
static int backings[BACKINGS];
static unsigned long long state = 0x9e3779b97f4a7c15ull;

static unsigned long long next(void)
{
	state ^= state << 13;
	state ^= state >> 7;
	state ^= state << 17;
	return state;
}

static unsigned below(unsigned limit)
{
	return limit ? (unsigned)(next() % limit) : 0;
}

static void fail(const char *why)
{
	printf("AVFS: FAIL fuzz: %s errno %d (%s)\n", why, errno, strerror(errno));
	fflush(stdout);
	exit(1);
}

static int coverage_on(void)
{
	int fd;

	mkdir("/sys", 0755);
	mount("sysfs", "/sys", "sysfs", 0, NULL);
	mount("debugfs", "/sys/kernel/debug", "debugfs", 0, NULL);
	fd = open("/sys/kernel/debug/kcov", O_RDWR);
	if (fd < 0 || ioctl(fd, KCOV_INIT_TRACE, COVER_SIZE))
		return 0;
	cover = mmap(NULL, COVER_SIZE * sizeof(unsigned long), PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (cover == MAP_FAILED || ioctl(fd, KCOV_ENABLE, KCOV_TRACE_PC)) {
		cover = NULL;
		return 0;
	}
	return 1;
}

/* How many program counters of the last call were never seen before. */
static unsigned reached(void)
{
	unsigned long count, i, fresh = 0;

	if (!cover)
		return 0;
	count = __atomic_load_n(&cover[0], __ATOMIC_RELAXED);
	if (count > COVER_SIZE - 1)
		count = COVER_SIZE - 1;
	for (i = 0; i < count; i++) {
		unsigned long pc = cover[i + 1];
		unsigned bit = (unsigned)((pc * 0x9e3779b97f4a7c15ull) >> 44);

		if (!(seen[bit / 8] & (1u << (bit % 8)))) {
			seen[bit / 8] |= 1u << (bit % 8);
			fresh++;
		}
	}
	return (unsigned)fresh;
}

static void a_path(char *out)
{
	static const char *const names[] = {"a", "b", "c", ".", "..", "", "x y", "\xc3\xa9", "deep"};
	unsigned parts = 1 + below(5), used = 0, i;

	for (i = 0; i < parts && used < PATH_ROOM - 300; i++) {
		if (i)
			out[used++] = '/';
		if (!below(40)) {
			unsigned longname = 250 + below(10);

			memset(out + used, 'n', longname);
			used += longname;
		} else {
			const char *name = names[below(sizeof(names) / sizeof(*names))];

			memcpy(out + used, name, strlen(name));
			used += strlen(name);
		}
	}
	out[used] = 0;
}

static void fresh_input(struct input *in)
{
	memset(in, 0, sizeof(*in));
	in->command = below(8) ? AVFS_IOC_ADD : (below(2) ? AVFS_IOC_VERSION : (below(4) ? AVFS_IOC_SEAL : next()));
	a_path(in->path);
	in->add.version = AVFS_ABI_VERSION;
	in->add.path_len = strlen(in->path);
	in->add.size = 4096;
	in->add.mtime = (long long)next();
	in->backing = below(BACKINGS);
}

static void mutate(struct input *in)
{
	switch (below(12)) {
	case 0: in->add.version = below(4) ? below(4) : (unsigned)next(); break;
	case 1: in->add.flags = below(4) ? below(4) : (unsigned)next(); break;
	case 2: in->add.path_len = below(3) ? below(PATH_ROOM) : (unsigned)next(); break;
	case 3: in->add.size = below(2) ? below(1u << 16) : next(); break;
	case 4: in->backing = below(BACKINGS + 3); break;
	case 5: in->pointer = below(4); break;
	case 6: in->argument = below(3); break;
	case 7: in->stranger = !below(4); break;
	case 8: a_path(in->path); in->add.path_len = strlen(in->path); break;
	case 9: in->path[below(PATH_ROOM - 1)] = (char)next(); break;
	case 10: in->command = below(2) ? AVFS_IOC_ADD : next(); break;
	default: in->add.path_len = strlen(in->path); in->add.version = AVFS_ABI_VERSION; break;
	}
}

static void run(int dir, const struct input *in)
{
	struct avfs_add add = in->add;
	void *unmapped = (void *)0x1000, *argument;

	add.backing_fd = in->backing < BACKINGS ? backings[in->backing] : 4000 + (int)in->backing;
	add.path = in->pointer == 0 ? (__u64)(uintptr_t)in->path : in->pointer == 1 ? 0 :
		   in->pointer == 2 ? (__u64)(uintptr_t)unmapped : ~0ull - 4095;
	argument = in->argument == 0 ? (void *)&add : in->argument == 1 ? NULL : unmapped;
	if (in->stranger)
		setfsuid(1000);
	if (cover)
		__atomic_store_n(&cover[0], 0, __ATOMIC_RELAXED);
	ioctl(dir, in->command, argument);
	if (in->stranger)
		setfsuid(0);
}

static void prepare_backings(void)
{
	static char block[4096];
	int pair[2], sock, i;

	memset(block, 7, sizeof(block));
	for (i = 0; i < 2; i++) {
		char name[32];
		int fd;

		snprintf(name, sizeof(name), "/tmp/fuzz-copy-%d", i);
		fd = open(name, O_WRONLY | O_CREAT | O_TRUNC, 0600);
		if (fd < 0 || write(fd, block, sizeof(block)) != sizeof(block) || close(fd))
			fail("cannot make a copy");
		backings[i] = open(name, O_RDONLY);
	}
	backings[2] = open("/tmp/fuzz-copy-0", O_RDWR); /* writable: refused, and it blocks adding the same file */
	backings[3] = open("/tmp", O_RDONLY | O_DIRECTORY);
	if (pipe(pair))
		fail("no pipe");
	backings[4] = pair[0];
	sock = socket(AF_UNIX, SOCK_STREAM, 0);
	backings[5] = sock;
	backings[6] = open("/proc/version", O_RDONLY);
	backings[7] = open("/proc/self/status", O_RDONLY);
}

static void mounted(int *dir)
{
	if (*dir >= 0) {
		close(*dir);
		umount2(MOUNT, MNT_DETACH);
	}
	if (mount("none", MOUNT, "avfs_lite", 0, below(2) ? "uid=0" : "uid=0,shared"))
		fail("cannot mount");
	*dir = open(MOUNT, O_RDONLY | O_DIRECTORY);
	if (*dir < 0)
		fail("cannot open the mount");
}

static void *racer(void *arg)
{
	struct input in;
	int *dir = arg;
	unsigned i;

	for (i = 0; i < 200; i++) {
		fresh_input(&in);
		ioctl(*dir, in.command, &in.add);
	}
	return NULL;
}

static unsigned seconds_asked(void)
{
	char line[1024] = {0};
	const char *found;
	int fd = open("/proc/cmdline", O_RDONLY);

	if (fd >= 0) {
		if (read(fd, line, sizeof(line) - 1) < 0)
			line[0] = 0;
		close(fd);
	}
	found = strstr(line, "avfs.fuzz="); /* a long fuzz run without a soak as long */
	if (found)
		return (unsigned)atoi(found + 10);
	found = strstr(line, "avfs.seconds=");
	return found ? (unsigned)atoi(found + 13) : 20;
}

int main(void)
{
	static struct input in;
	unsigned long long runs = 0;
	unsigned seconds = seconds_asked();
	int guided = coverage_on(), dir = -1;
	time_t end = time(NULL) + seconds;

	mkdir(MOUNT, 0755);
	prepare_backings();
	mounted(&dir);
	while (time(NULL) < end) {
		pthread_t other;
		int raced = !below(5000);

		if (kept && below(4)) {
			unsigned changes = 1 + below(4);

			in = corpus[below(kept)];
			while (changes--)
				mutate(&in);
		} else {
			fresh_input(&in);
		}
		if (raced && pthread_create(&other, NULL, racer, &dir))
			fail("no thread");
		run(dir, &in);
		if (raced)
			pthread_join(other, NULL);
		runs++;
		if (reached()) {
			corpus[kept < CORPUS ? kept++ : below(CORPUS)] = in;
		}
		if (!(runs % 3000) || (in.command == AVFS_IOC_SEAL && !below(3)))
			mounted(&dir); /* a sealed or full tree takes nothing more */
	}
	close(dir);
	if (umount(MOUNT))
		fail("cannot unmount");
	printf("AVFS: fuzz %llu calls, %u inputs kept%s\n", runs, kept, guided ? "" : ", WITHOUT coverage (no KCOV)");
	fflush(stdout);
	return 0;
}
