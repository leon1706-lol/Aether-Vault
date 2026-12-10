// libFuzzer harness for SHA256: the hash must not depend on how the input is split across update() calls, and the
// dispatched backend must agree with the portable scalar one.
#include <cstdint>
#include <cstdlib>
#include <string>

#include "sha256.h"

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    const std::string whole = SHA256::hash_bytes(data, size);

    SHA256 split;
    size_t pos = 0;
    // The first input byte picks the chunk length, so the fuzzer explores block-boundary splits.
    const size_t step = size ? (data[0] % 97) + 1 : 1;
    while (pos < size) {
        const size_t n = (size - pos < step) ? size - pos : step;
        split.update(data + pos, n);
        pos += n;
    }
    if (split.hexdigest() != whole) abort();

    if (!SHA256::set_backend("scalar")) abort();
    const std::string scalar = SHA256::hash_bytes(data, size);
    SHA256::set_backend("auto");
    if (scalar != whole) abort();
    return 0;
}
