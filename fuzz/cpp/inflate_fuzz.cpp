// libFuzzer harness for the zlib decompressor (src/inflate.h): any input either inflates within the cap or throws.
#include <cstdint>
#include <cstdlib>
#include <exception>
#include <string>

#include "inflate.h"

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    const std::string input(reinterpret_cast<const char *>(data), size);
    try {
        if (av::inflate::zlib_inflate(input, 1u << 20).size() > (1u << 20)) abort();
    } catch (const std::exception &) {
    }
    return 0;
}
