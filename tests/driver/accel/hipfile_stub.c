/* A stand-in for libhipfile with the ABI of hipfile.h 0.8; "graphics memory" is ordinary memory. */
#include <stddef.h>
#include <stdlib.h>
#include <unistd.h>

typedef struct { int err; int hip_drv_err; } hipFileError_t;
typedef struct { int type; union { int fd; void *hFile; } handle; const void *fs_ops; } hipFileDescr_t;

static int refused(void) { const char *v = getenv("STUB_HIPFILE"); return v && v[0] == 'r'; }

hipFileError_t hipFileHandleRegister(void **fh, hipFileDescr_t *descr) {
    hipFileError_t out = {0, 0};
    if (refused() || descr->type != 1 || descr->fs_ops) { out.err = 5008; return out; }
    int *kept = malloc(sizeof(int));
    *kept = descr->handle.fd;
    *fh = kept;
    return out;
}

void hipFileHandleDeregister(void *fh) { free(fh); }

ssize_t hipFileRead(void *fh, void *base, size_t size, off_t file_offset, off_t buffer_offset) {
    const char *v = getenv("STUB_HIPFILE");
    if (v && v[0] == 'e') return -5008;
    if (size > 7) size = 7; /* short reads, as the real call may return */
    return pread(*(int *)fh, (char *)base + buffer_offset, size, file_offset);
}
