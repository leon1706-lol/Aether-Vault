/* SPDX-License-Identifier: GPL-2.0-only OR LicenseRef-PolyForm-Noncommercial-1.0.0 */
/* What the module accepts. Pure C, so it also compiles in user space, where it is tested against the cases of the Lean
 * model `formal/AetherVaultFormal/DriverKernel.lean` (the Python side is av_driver/rules/kernelpath.py). */
#ifndef AVFS_RULES_H
#define AVFS_RULES_H

#define AVFS_NAME_MAX 255u
#define AVFS_PATH_MAX 4095u

/* A relative path of `/`-separated names: no empty name, no "." or "..", no zero byte, within the limits. */
static inline int avfs_path_accepted(const char *path, unsigned long len)
{
	unsigned long start = 0, i;

	if (len == 0 || len > AVFS_PATH_MAX)
		return 0;
	for (i = 0; i <= len; i++) {
		unsigned long size;

		if (i < len && path[i] == '\0')
			return 0;
		if (i < len && path[i] != '/')
			continue;
		size = i - start;
		if (size == 0 || size > AVFS_NAME_MAX)
			return 0;
		if (path[start] == '.' && (size == 1 || (size == 2 && path[start + 1] == '.')))
			return 0;
		start = i + 1;
	}
	return 1;
}

#endif
