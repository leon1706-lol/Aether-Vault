/* mount REPO REF PATH: mounts a version, prints the mounts, then takes it down again. */
#include <stdio.h>
#include <stdlib.h>

#include "av_driver.h"

static int run(int argc, char **argv);

#ifdef _WIN32
#include <windows.h>
/* The library takes UTF-8; Windows hands a program its arguments as UTF-16. */
int wmain(int argc, wchar_t **wide) {
    char **argv = calloc((size_t)argc + 1, sizeof *argv);
    for (int i = 0; argv && i < argc; ++i) {
        const int size = WideCharToMultiByte(CP_UTF8, 0, wide[i], -1, NULL, 0, NULL, NULL);
        argv[i] = malloc((size_t)size);
        if (argv[i]) WideCharToMultiByte(CP_UTF8, 0, wide[i], -1, argv[i], size, NULL, NULL);
    }
    return argv ? run(argc, argv) : AV_DRIVER_ERR_VALIDATION;
}
#else
int main(int argc, char **argv) { return run(argc, argv); }
#endif

static int run(int argc, char **argv) {
    av_driver *driver = NULL;
    char json[65536];
    int code = av_driver_open(&driver);
    if (code != AV_DRIVER_OK) {
        fprintf(stderr, "%s\n", av_driver_last_error(NULL));
        return code;
    }
    if (argc == 4) code = av_driver_mount(driver, argv[1], argv[2], argv[3], NULL);
    if (code == AV_DRIVER_OK) code = av_driver_status(driver, json, sizeof json, NULL);
    if (code == AV_DRIVER_OK) puts(json);
    if (code == AV_DRIVER_OK && argc == 4) code = av_driver_unmount(driver, argv[3], 0);
    if (code != AV_DRIVER_OK) fprintf(stderr, "%s\n", av_driver_last_error(driver));
    av_driver_close(driver);
    return code;
}
