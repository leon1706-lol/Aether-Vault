/* C client of the AV Driver runtime, for programs that are not written in Python.
 *
 * It talks to a runtime that is already running (`av driver start`, or any `av fs mount`); it never starts one. All strings
 * are UTF-8. Every function returns AV_DRIVER_OK or one of the published exit codes of `av`; av_driver_last_error() says
 * what happened. Nothing throws across this border. A handle may be used by one thread at a time.
 */
#ifndef AV_DRIVER_H
#define AV_DRIVER_H

#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AV_DRIVER_ABI_VERSION 1

#define AV_DRIVER_OK 0
#define AV_DRIVER_ERR_AUTH 12
#define AV_DRIVER_ERR_BRANCH_MOVED 14
#define AV_DRIVER_ERR_VALIDATION 15
#define AV_DRIVER_ERR_FORMAT 25
#define AV_DRIVER_ERR_INTEGRITY 26
#define AV_DRIVER_ERR_REQUIRED 28
#define AV_DRIVER_ERR_MOUNT 29

typedef struct av_driver av_driver;

/* The ABI this library was built with; compare with AV_DRIVER_ABI_VERSION. */
int av_driver_abi_version(void);

int av_driver_open(av_driver **out);
void av_driver_close(av_driver *driver); /* NULL is allowed; mounts stay */

/* Mounts `ref` (NULL: HEAD) of the local repository `repo` at the empty folder `path`. `mode` is "read-only" (also for NULL)
 * or "overlay". */
int av_driver_mount(av_driver *driver, const char *repo, const char *ref, const char *path, const char *mode);

/* `target` is a mount's path, name or id. `discard` non-zero drops an overlay's changes; else they keep it mounted. */
int av_driver_unmount(av_driver *driver, const char *target, int discard);

/* The mounts as JSON ({"mounts": [...]}), NUL-terminated. When `capacity` is too small nothing is written and
 * AV_DRIVER_ERR_VALIDATION is returned; `needed` (if not NULL) always gets the size to allocate. */
int av_driver_status(av_driver *driver, char *json, size_t capacity, size_t *needed);

/* The last failure on this handle, or with NULL the last failure of av_driver_open on this thread. Never NULL. */
const char *av_driver_last_error(const av_driver *driver);

#ifdef __cplusplus
}
#endif
#endif
