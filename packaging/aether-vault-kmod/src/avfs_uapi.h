/* SPDX-License-Identifier: GPL-2.0-only OR LicenseRef-PolyForm-Noncommercial-1.0.0 */
/* The interface between the AV Driver runtime and the module: ioctls on a folder of a mounted `avfs_lite` tree. Fixed
 * sizes, copied once; a new field means a new version. */
#ifndef AVFS_UAPI_H
#define AVFS_UAPI_H

#include <linux/ioctl.h>
#include <linux/types.h>

#define AVFS_ABI_VERSION 1
#define AVFS_ADD_VERITY 1u /* refuse a file the file system does not keep unchangeable itself (fs-verity) */

struct avfs_add {
	__u32 version;    /* AVFS_ABI_VERSION */
	__u32 flags;      /* AVFS_ADD_* */
	__s32 backing_fd; /* the verified copy, open for reading only */
	__u32 path_len;
	__u64 path;       /* user pointer to the relative path, not terminated */
	__u64 size;       /* what the file must be */
	__s64 mtime;      /* seconds */
};

#define AVFS_IOC_VERSION _IOR(0xA7, 1, __u32)
#define AVFS_IOC_ADD _IOW(0xA7, 2, struct avfs_add)
#define AVFS_IOC_SEAL _IO(0xA7, 3) /* nothing is added after this */

#endif
