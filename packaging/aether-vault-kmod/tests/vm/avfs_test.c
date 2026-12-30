/* SPDX-License-Identifier: GPL-2.0-only */
/* Runs as init inside a test virtual machine: every behaviour of the module, then a soak of `seconds` (argument) with
 * threads reading, mapping, listing, adding and unmounting. Prints "AVFS: PASS" or "AVFS: FAIL <where>". */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <fcntl.h>
#include <linux/fsverity.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/sendfile.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "avfs_uapi.h"

#ifndef AVFS_MODULE /* the module under test; anything with the same interface passes the same suite */
#define AVFS_MODULE "avfs_lite"
#endif

static const char *where = "start";

#define CHECK(condition)                                                                                          \
	do {                                                                                                      \
		if (!(condition)) {                                                                               \
			printf("AVFS: FAIL %s line %d errno %d (%s)\n", where, __LINE__, errno, strerror(errno)); \
			fflush(stdout);                                                                           \
			sync();                                                                                   \
			reboot(RB_POWER_OFF);                                                                     \
			exit(1);                                                                                  \
		}                                                                                                 \
	} while (0)
#define FAILS(expression, code) CHECK((expression) == -1 && errno == (code))

static void fill(unsigned char *data, size_t size, unsigned seed)
{
	for (size_t i = 0; i < size; i++)
		data[i] = (unsigned char)(rand_r(&seed) >> 3);
}

static void write_file(const char *path, const unsigned char *data, size_t size)
{
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);

	CHECK(fd >= 0);
	CHECK(write(fd, data, size) == (ssize_t)size);
	CHECK(close(fd) == 0);
}

static int add(int dir, const char *path, int backing, uint64_t size, unsigned flags, unsigned version, size_t len)
{
	struct avfs_add a = { .version = version, .flags = flags, .backing_fd = backing, .path_len = (uint32_t)len,
			      .path = (uintptr_t)path, .size = size, .mtime = 1700000000 };

	return ioctl(dir, AVFS_IOC_ADD, &a);
}

static int add_file(int dir, const char *path, const char *copy, uint64_t size)
{
	int fd = open(copy, O_RDONLY);

	CHECK(fd >= 0);
	int result = add(dir, path, fd, size, 0, AVFS_ABI_VERSION, strlen(path));
	int saved = errno;

	close(fd);
	errno = saved;
	return result;
}

static void same(const char *path, const unsigned char *data, size_t size)
{
	int fd = open(path, O_RDONLY);
	unsigned char *got = malloc(size + 16);
	size_t at = 0;
	ssize_t n;

	CHECK(fd >= 0 && got);
	while ((n = read(fd, got + at, size + 16 - at)) > 0)
		at += n;
	CHECK(n == 0 && at == size && !memcmp(got, data, size));
	if (size > 100) {
		CHECK(pread(fd, got, 37, size - 20) == 20 && !memcmp(got, data + size - 20, 20));
		CHECK(pread(fd, got, 37, size) == 0 && pread(fd, got, 37, size + 1000) == 0);
	}
	if (size) {
		void *map = mmap(NULL, size, PROT_READ, MAP_PRIVATE, fd, 0);
		void *shared = mmap(NULL, size, PROT_READ, MAP_SHARED, fd, 0);
		int pipes[2], out;
		off_t from = 0;

		CHECK(map != MAP_FAILED && !memcmp(map, data, size));
		CHECK(shared != MAP_FAILED && !memcmp(shared, data, size));
		FAILS(mprotect(shared, size, PROT_READ | PROT_WRITE), EACCES);
		munmap(map, size);
		munmap(shared, size);
		CHECK(pipe(pipes) == 0);
		ssize_t spliced = splice(fd, &from, pipes[1], NULL, size < 4096 ? size : 4096, 0);
		CHECK(spliced > 0 && read(pipes[0], got, spliced) == spliced && !memcmp(got, data, spliced));
		close(pipes[0]);
		close(pipes[1]);
		out = open("/tmp/sent", O_WRONLY | O_CREAT | O_TRUNC, 0600);
		from = 0;
		CHECK(out >= 0 && sendfile(out, fd, &from, size) > 0);
		close(out);
	}
	free(got);
	close(fd);
}

static void refusals(int dir, const char *copy, uint64_t size)
{
	static const char *bad[] = { "..", ".", "a/..", "../a", "a//b", "/a", "a/", "a/./b" };
	int fd = open(copy, O_RDONLY), writing;
	char long_name[300];
	uint32_t version = 0;

	where = "refusals";
	CHECK(fd >= 0);
	CHECK(ioctl(dir, AVFS_IOC_VERSION, &version) == 0 && version == AVFS_ABI_VERSION);
	for (size_t i = 0; i < sizeof(bad) / sizeof(*bad); i++)
		FAILS(add(dir, bad[i], fd, size, 0, 1, strlen(bad[i])), EINVAL);
	FAILS(add(dir, "a\0b", fd, size, 0, 1, 3), EINVAL);
	memset(long_name, 'x', sizeof(long_name));
	FAILS(add(dir, long_name, fd, size, 0, 1, 256), EINVAL);
	FAILS(add(dir, "x", fd, size, 0, 1, 0), ENAMETOOLONG);
	FAILS(add(dir, "x", fd, size, 0, 1, 4096), ENAMETOOLONG);
	FAILS(add(dir, "x", fd, size, 0, 2, 1), EINVAL);
	FAILS(add(dir, "x", fd, size, 8, 1, 1), EINVAL);
	FAILS(add(dir, "x", fd, size + 1, 0, 1, 1), EINVAL);
	FAILS(add(dir, "x", 999, size, 0, 1, 1), EBADF);
	FAILS(add(dir, (const char *)1, fd, size, 0, 1, 4), EFAULT);
	FAILS(ioctl(dir, AVFS_IOC_ADD, (void *)1), EFAULT);
	FAILS(ioctl(dir, 0x1234, 0), ENOTTY);
	FAILS(add(dir, "x", fd, size, AVFS_ADD_VERITY, 1, 1), ENOKEY);
	writing = open(copy, O_RDWR);
	CHECK(writing >= 0);
	FAILS(add(dir, "x", writing, size, 0, 1, 1), EINVAL);
	FAILS(add(dir, "x", fd, size, 0, 1, 1), ETXTBSY); /* somebody still writes the copy */
	close(writing);
	writing = open("/tmp", O_RDONLY);
	FAILS(add(dir, "x", writing, size, 0, 1, 1), EINVAL);
	close(writing);
	close(fd);
}

/* Another user: cannot change the tree, and reads nothing unless the mount is `shared`. */
static void as_somebody_else(uint64_t size, int shared)
{
	pid_t child = fork();
	int status;

	CHECK(child >= 0);
	if (!child) {
		int dir;

		if (setgid(1000) || setuid(1000))
			_exit(2);
		dir = open("/mnt", O_RDONLY | O_DIRECTORY);
		if (!shared)
			_exit(dir < 0 && errno == EACCES && open("/mnt/empty", O_RDONLY) < 0 && errno == EACCES ? 0 : 3);
		if (dir < 0 || open("/mnt/empty", O_RDONLY) < 0)
			_exit(4);
		if (add(dir, "theirs", -1, size, 0, 1, 6) != -1 || errno != EPERM)
			_exit(5);
		if (ioctl(dir, AVFS_IOC_SEAL) != -1 || errno != EPERM)
			_exit(6);
		_exit(0);
	}
	CHECK(waitpid(child, &status, 0) == child);
	CHECK(WIFEXITED(status) && !WEXITSTATUS(status));
}

#define SIZE (5u * 1024 * 1024 + 123)

static unsigned char content[SIZE];

/* The mount table names who may add files and whether others may read. */
static void shows_its_options(void)
{
	static char table[8192];
	int fd = open("/proc/mounts", O_RDONLY);
	ssize_t got;

	CHECK(fd >= 0);
	got = read(fd, table, sizeof(table) - 1);
	CHECK(got > 0 && close(fd) == 0);
	table[got] = 0;
	CHECK(strstr(table, "/mnt avfs_lite ro,") && strstr(table, ",uid=0 0 0"));
	CHECK(strstr(table, "/mnt2 avfs_lite ro,") && strstr(table, ",uid=0,shared 0 0"));
}

static void behaviour(void)
{
	struct statfs fs;
	struct stat st;
	int dir, fd, count = 0;
	DIR *listing;
	char path[512], name[64];

	where = "mount";
	CHECK(mount("none", "/mnt", "avfs_lite", 0, "uid=0") == 0);
	dir = open("/mnt", O_RDONLY | O_DIRECTORY);
	CHECK(dir >= 0);
	refusals(dir, "/tmp/copy", SIZE);
	where = "add";
	CHECK(add_file(dir, "a/b/model.bin", "/tmp/copy", SIZE) == 0);
	CHECK(add_file(dir, "empty", "/tmp/empty", 0) == 0);
	CHECK(add_file(dir, "a/c ü.txt", "/tmp/copy", SIZE) == 0);
	FAILS(add_file(dir, "a/b/model.bin", "/tmp/copy", SIZE), EEXIST);
	FAILS(add_file(dir, "a/b", "/tmp/copy", SIZE), EEXIST);
	FAILS(add_file(dir, "empty/below", "/tmp/copy", SIZE), EEXIST);
	FAILS(stat("/mnt/later", &st), ENOENT);
	for (int i = 0; i < 20000; i++) {
		snprintf(path, sizeof(path), "many/%05d", i);
		CHECK(add_file(dir, path, "/tmp/empty", 0) == 0);
	}
	CHECK(add_file(dir, "later", "/tmp/empty", 0) == 0);
	CHECK(stat("/mnt/later", &st) == 0);
	as_somebody_else(SIZE, 0);
	int open_to_all;

	CHECK(mount("none", "/mnt2", "avfs_lite", 0, "uid=0,shared") == 0);
	open_to_all = open("/mnt2", O_RDONLY | O_DIRECTORY);
	CHECK(add_file(open_to_all, "empty", "/tmp/empty", 0) == 0);
	close(open_to_all);
	shows_its_options();
	CHECK(mount("/mnt2", "/mnt", NULL, MS_BIND, NULL) == 0);
	as_somebody_else(SIZE, 1);
	CHECK(umount("/mnt") == 0 && umount("/mnt2") == 0);

	where = "protected";
	FAILS(open("/tmp/copy", O_WRONLY), ETXTBSY);
	FAILS(truncate("/tmp/copy", 1), ETXTBSY);
	CHECK(unlink("/tmp/copy") == 0); /* eviction: the module still holds the content */

	CHECK(ioctl(dir, AVFS_IOC_SEAL) == 0);
	FAILS(add_file(dir, "after", "/tmp/empty", 0), EROFS);

	where = "read";
	same("/mnt/a/b/model.bin", content, SIZE);
	same("/mnt/a/c ü.txt", content, SIZE);
	CHECK(stat("/mnt/empty", &st) == 0 && st.st_size == 0 && (st.st_mode & 0777) == 0400 && st.st_mtime == 1700000000);
	CHECK(stat("/mnt/a/b", &st) == 0 && S_ISDIR(st.st_mode));
	FAILS(stat("/mnt/nothing", &st), ENOENT);
	CHECK(statfs("/mnt", &fs) == 0 && fs.f_files >= 20000);

	where = "readdir";
	listing = opendir("/mnt/many");
	CHECK(listing);
	for (struct dirent *entry; (entry = readdir(listing));) {
		if (entry->d_name[0] == '.')
			continue;
		snprintf(name, sizeof(name), "%05d", count);
		CHECK(!strcmp(entry->d_name, name));
		count++;
	}
	CHECK(count == 20000);
	rewinddir(listing);
	seekdir(listing, telldir(listing));
	CHECK(readdir(listing));
	closedir(listing);

	where = "read-only";
	FAILS(open("/mnt/empty", O_WRONLY), EROFS);
	FAILS(open("/mnt/new", O_WRONLY | O_CREAT, 0600), EROFS);
	FAILS(unlink("/mnt/empty"), EROFS);
	FAILS(mkdir("/mnt/dir", 0700), EROFS);
	FAILS(rename("/mnt/empty", "/mnt/full"), EROFS);
	FAILS(chmod("/mnt/empty", 0600), EROFS);
	FAILS(open("/mnt/empty", O_RDONLY | O_DIRECT), EINVAL);

	where = "stacking";
	fd = open("/mnt/a/b/model.bin", O_RDONLY);
	CHECK(fd >= 0 && mount("none", "/mnt2", "avfs_lite", 0, "uid=0") == 0);
	int other = open("/mnt2", O_RDONLY | O_DIRECTORY);
	FAILS(add(other, "again", fd, SIZE, 0, 1, 5), ELOOP);
	close(other);
	CHECK(umount("/mnt2") == 0);

	where = "unmount";
	FAILS(umount("/mnt"), EBUSY);
	close(fd);
	close(dir);
	CHECK(umount("/mnt") == 0);
	write_file("/tmp/copy", content, SIZE);
	fd = open("/tmp/copy", O_WRONLY); /* released with the mount */
	CHECK(fd >= 0);
	close(fd);
}

static void verity(void)
{
	struct fsverity_enable_arg enable = { .version = 1, .hash_algorithm = FS_VERITY_HASH_ALG_SHA256, .block_size = 4096 };
	int fd, dir;

	where = "verity";
	if (mount("/dev/vda", "/disk", "ext4", 0, NULL)) {
		printf("AVFS: verity skipped (no ext4 disk: %s)\n", strerror(errno));
		return;
	}
	write_file("/disk/sealed", content, 100000);
	fd = open("/disk/sealed", O_RDONLY);
	CHECK(fd >= 0 && ioctl(fd, FS_IOC_ENABLE_VERITY, &enable) == 0);
	CHECK(mount("none", "/mnt", "avfs_lite", 0, "uid=0") == 0);
	dir = open("/mnt", O_RDONLY | O_DIRECTORY);
	CHECK(add(dir, "sealed", fd, 100000, AVFS_ADD_VERITY, 1, 6) == 0);
	close(fd);
	close(dir);
	same("/mnt/sealed", content, 100000);
	CHECK(umount("/mnt") == 0 && umount("/disk") == 0);
}

/* Random calls with random arguments: whatever comes in, the kernel stays sound and the tree stays readable. Paths sit
 * against an unreadable page, so that reading one byte too many is an error. */
static void fuzz(int calls)
{
	static const char alphabet[] = { 'a', 'b', '.', '.', '/', '/', 0, '\\', (char)0xc3, (char)0xbc, ' ', 'x' };
	static const char *options[] = { "uid=0", "uid=", "uid=4294967295", "uid=-1", "uid=abc", "shared", "shared=1",
					 "nonsense", "uid=0,uid=1,shared,shared", "" };
	long page = sysconf(_SC_PAGESIZE);
	char *guard = mmap(NULL, 3 * page, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	unsigned seed = 7;
	int dir = -1, fds[6], accepted = 0;

	where = "fuzz";
	CHECK(guard != MAP_FAILED && mprotect(guard + 2 * page, page, PROT_NONE) == 0);
	fds[0] = open("/tmp/copy", O_RDONLY);
	fds[1] = open("/tmp/empty", O_RDONLY);
	fds[2] = open("/tmp", O_RDONLY);
	fds[3] = open("/proc/cmdline", O_RDONLY);
	fds[4] = 999;
	fds[5] = -1;
	CHECK(fds[0] >= 0 && fds[1] >= 0 && fds[2] >= 0);
	for (int call = 0; call < calls; call++) {
		if (call % 2000 == 0) {
			if (dir >= 0) {
				close(dir);
				CHECK(umount("/mnt") == 0);
			}
			if (mount("none", "/mnt", "avfs_lite", 0, options[rand_r(&seed) % 10]))
				CHECK(errno == EINVAL && mount("none", "/mnt", "avfs_lite", 0, "uid=0") == 0);
			else if (access("/mnt", R_OK)) /* mounted for somebody else: start again as us */
				CHECK(umount("/mnt") == 0 && mount("none", "/mnt", "avfs_lite", 0, "uid=0") == 0);
			dir = open("/mnt", O_RDONLY | O_DIRECTORY);
			CHECK(dir >= 0);
		}
		size_t len = rand_r(&seed) % (rand_r(&seed) % 8 ? 24 : 600);
		char *path = guard + 2 * page - len;

		for (size_t i = 0; i < len; i++)
			path[i] = alphabet[rand_r(&seed) % sizeof(alphabet)];
		struct avfs_add a = { .version = rand_r(&seed) % 10 ? 1 : rand_r(&seed),
				      .flags = rand_r(&seed) % 10 ? 0 : rand_r(&seed) % 8,
				      .backing_fd = fds[rand_r(&seed) % (rand_r(&seed) % 4 ? 2 : 6)],
				      .path_len = rand_r(&seed) % 20 ? len : len + rand_r(&seed) % 5000,
				      .path = rand_r(&seed) % 40 ? (uintptr_t)path : (uintptr_t)rand_r(&seed),
				      .mtime = (int64_t)rand_r(&seed) * rand_r(&seed) - rand_r(&seed) };

		a.size = a.backing_fd == fds[0] ? SIZE : 0;
		if (rand_r(&seed) % 30 == 0)
			a.size = (uint64_t)rand_r(&seed) << (rand_r(&seed) % 40);
		unsigned cmd = rand_r(&seed) % 20 ? AVFS_IOC_ADD : _IOC(rand_r(&seed) % 4, 0xA7, rand_r(&seed) % 6, rand_r(&seed) % 64);
		void *arg = rand_r(&seed) % 40 ? (void *)&a : (void *)(uintptr_t)rand_r(&seed);

		if (cmd == AVFS_IOC_SEAL && rand_r(&seed) % 100)
			continue;
		if (ioctl(dir, cmd, arg) == 0 && cmd == AVFS_IOC_ADD)
			accepted++;
		if (rand_r(&seed) % 200 == 0) {
			DIR *listing = opendir("/mnt");

			CHECK(listing);
			for (struct dirent *entry; (entry = readdir(listing));) {
				struct stat st;

				if (entry->d_name[0] != '.' || entry->d_name[1])
					CHECK(fstatat(dirfd(listing), entry->d_name, &st, 0) == 0);
			}
			closedir(listing);
		}
	}
	close(dir);
	CHECK(umount("/mnt") == 0);
	for (int i = 0; i < 4; i++)
		close(fds[i]);
	munmap(guard, 3 * page);
	CHECK(accepted > 100);
	printf("AVFS: fuzz done, %d calls, %d accepted\n", calls, accepted);
}

static volatile int stop;
/* writers first: with readers always inside, unmounting would otherwise wait for ever */
static pthread_rwlock_t mounted = PTHREAD_RWLOCK_WRITER_NONRECURSIVE_INITIALIZER_NP;

static void *reader(void *arg)
{
	unsigned seed = (unsigned)(uintptr_t)arg;
	unsigned char block[65536];
	char path[64];
	struct stat st;

	while (!stop) {
		pthread_rwlock_rdlock(&mounted);
		snprintf(path, sizeof(path), "/mnt/s/%u", rand_r(&seed) % 40);
		int fd = open(path, O_RDONLY);

		if (fd >= 0) {
			size_t at = rand_r(&seed) % SIZE, len = rand_r(&seed) % sizeof(block);
			ssize_t n = pread(fd, block, len, at);

			CHECK(n >= 0 && !memcmp(block, content + at, n));
			if (rand_r(&seed) % 8 == 0) {
				unsigned char *map = mmap(NULL, SIZE, PROT_READ, MAP_PRIVATE, fd, 0);

				CHECK(map != MAP_FAILED && map[at] == content[at]);
				munmap(map, SIZE);
			}
			close(fd);
		} else {
			CHECK(errno == ENOENT);
		}
		if (rand_r(&seed) % 16 == 0) {
			DIR *listing = opendir("/mnt/s");

			if (listing) {
				while (readdir(listing))
					;
				closedir(listing);
			}
			stat("/mnt/s/none", &st);
		}
		pthread_rwlock_unlock(&mounted);
	}
	return NULL;
}

static void soak(int seconds)
{
	pthread_t threads[6];
	time_t end = time(NULL) + seconds;
	unsigned long rounds = 0, adds = 0;

	where = "soak";
	pthread_rwlock_wrlock(&mounted);
	for (int i = 0; i < 6; i++)
		CHECK(!pthread_create(&threads[i], NULL, reader, (void *)(uintptr_t)(i + 1)));
	do {
		CHECK(mount("none", "/mnt", "avfs_lite", 0, "uid=0") == 0);
		int dir = open("/mnt", O_RDONLY | O_DIRECTORY);

		CHECK(dir >= 0);
		pthread_rwlock_unlock(&mounted); /* readers run while files are still arriving */
		for (int i = 0; i < 40; i++, adds++) {
			char path[32];

			snprintf(path, sizeof(path), "s/%d", i);
			CHECK(add_file(dir, path, "/tmp/copy", SIZE) == 0);
			usleep(500);
		}
		CHECK(ioctl(dir, AVFS_IOC_SEAL) == 0);
		usleep(20000);
		close(dir);
		pthread_rwlock_wrlock(&mounted);
		CHECK(umount("/mnt") == 0);
		if (++rounds % 500 == 0) {
			printf("AVFS: soak %lu rounds\n", rounds);
			fflush(stdout);
		}
	} while (time(NULL) < end);
	stop = 1;
	pthread_rwlock_unlock(&mounted);
	for (int i = 0; i < 6; i++)
		pthread_join(threads[i], NULL);
	printf("AVFS: soak done, %lu mounts, %lu files\n", rounds, adds);
}

/* The process handing files over is killed at a random moment: whatever had arrived stays whole and readable, and the
 * mount can still be sealed and taken down. */
static void killed_while_adding(int times)
{
	unsigned seed = 23;
	unsigned long arrived = 0;

	where = "killed while adding";
	for (int i = 0; i < times; i++) {
		CHECK(mount("none", "/mnt", "avfs_lite", 0, "uid=0") == 0);
		int dir = open("/mnt", O_RDONLY | O_DIRECTORY);
		CHECK(dir >= 0);
		pid_t child = fork();

		CHECK(child >= 0);
		if (!child) {
			char path[32];

			for (int f = 0; f < 4000; f++) {
				snprintf(path, sizeof(path), "k/%d", f);
				if (add_file(dir, path, "/tmp/copy", SIZE))
					_exit(1);
			}
			pause();
			_exit(0);
		}
		usleep(rand_r(&seed) % 20000);
		CHECK(kill(child, SIGKILL) == 0);
		int status;

		CHECK(waitpid(child, &status, 0) == child && WIFSIGNALED(status));
		CHECK(ioctl(dir, AVFS_IOC_SEAL) == 0);
		DIR *listing = opendir("/mnt/k");

		if (listing) {
			for (struct dirent *entry; (entry = readdir(listing));) {
				char path[300];

				if (entry->d_name[0] == '.')
					continue;
				snprintf(path, sizeof(path), "/mnt/k/%s", entry->d_name);
				if (arrived++ % 16 == 0)
					same(path, content, SIZE);
			}
			closedir(listing);
		}
		close(dir);
		CHECK(umount("/mnt") == 0);
	}
	CHECK(arrived > 0);
	printf("AVFS: killed while adding %d times, %lu files stayed whole\n", times, arrived);
}

static void modules_again_and_again(int times)
{
	static unsigned char image[4u << 20];
	int fd = open("/avfs_lite.ko", O_RDONLY);
	ssize_t size;

	where = "load and unload";
	CHECK(fd >= 0);
	size = read(fd, image, sizeof(image));
	CHECK(size > 0);
	close(fd);
	for (int i = 0; i < times; i++) {
		CHECK(syscall(SYS_init_module, image, (unsigned long)size, "") == 0);
		CHECK(mount("none", "/mnt", "avfs_lite", 0, NULL) == 0);
		FAILS(syscall(SYS_delete_module, AVFS_MODULE, O_NONBLOCK), EWOULDBLOCK); /* in use */
		CHECK(umount("/mnt") == 0);
		CHECK(syscall(SYS_delete_module, AVFS_MODULE, O_NONBLOCK) == 0);
	}
	CHECK(syscall(SYS_init_module, image, (unsigned long)size, "") == 0);
}

/* The kernel's line counters for the module, printed as hexadecimal for run.sh (only in a kernel with GCOV). */
static int dump_counters(const char *folder, int depth)
{
	DIR *dir = opendir(folder);
	struct dirent *entry;
	int found = 0;

	while (dir && !found && (entry = readdir(dir))) {
		char path[PATH_MAX];

		if (entry->d_name[0] == '.' || depth > 16)
			continue;
		snprintf(path, sizeof(path), "%s/%s", folder, entry->d_name);
		if (entry->d_type == DT_DIR) {
			found = dump_counters(path, depth + 1);
		} else if (!strcmp(entry->d_name, AVFS_MODULE ".gcda")) {
			unsigned char bytes[32];
			int fd = open(path, O_RDONLY);
			ssize_t got;

			while (fd >= 0 && (got = read(fd, bytes, sizeof(bytes))) > 0) {
				printf("GCDA ");
				for (ssize_t i = 0; i < got; i++)
					printf("%02x", bytes[i]);
				printf("\n");
				found = 1;
			}
		}
	}
	if (dir)
		closedir(dir);
	return found;
}

int main(void)
{
	char line[512] = "";
	int seconds = 20, fd;

	setvbuf(stdout, NULL, _IOLBF, 0);
	mount("proc", "/proc", "proc", 0, NULL);
	mount("devtmpfs", "/dev", "devtmpfs", 0, NULL);
	CHECK(mount("tmpfs", "/tmp", "tmpfs", 0, "size=200m") == 0);
	fd = open("/proc/cmdline", O_RDONLY);
	if (fd >= 0 && read(fd, line, sizeof(line) - 1) > 0 && strstr(line, "avfs.seconds="))
		seconds = atoi(strstr(line, "avfs.seconds=") + 13);
	fill(content, SIZE, 42);
	write_file("/tmp/copy", content, SIZE);
	write_file("/tmp/empty", content, 0);
	modules_again_and_again(1000);
	behaviour();
	verity();
	write_file("/tmp/copy", content, SIZE);
	fuzz(200000);
	killed_while_adding(200);
	soak(seconds);
	where = "further test";
	if (access("/extra", X_OK) == 0) { /* a module's own further test; it prints its own lines */
		pid_t child = fork();
		int status;

		if (!child) {
			execl("/extra", "/extra", (char *)0);
			_exit(127);
		}
		CHECK(child > 0 && waitpid(child, &status, 0) == child && WIFEXITED(status) && !WEXITSTATUS(status));
	}
	where = "kernel log";
	CHECK(syscall(SYS_delete_module, AVFS_MODULE, O_NONBLOCK) == 0);
	if (strstr(line, "avfs.gcov=1")) {
		mkdir("/sys", 0755);
		mount("sysfs", "/sys", "sysfs", 0, NULL);
		mount("debugfs", "/sys/kernel/debug", "debugfs", 0, NULL);
		where = "line counters";
		CHECK(dump_counters("/sys/kernel/debug/gcov", 0));
	}
	printf("AVFS: PASS\n");
	fflush(stdout);
	sync();
	reboot(RB_POWER_OFF);
	return 0;
}
