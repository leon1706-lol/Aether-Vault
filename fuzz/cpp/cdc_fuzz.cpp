// libFuzzer harness for the CDC cut decision (src/cdc.h): the first bytes pick min/avg/max and the rest is the file. Each
// cut respects the size bounds, cuts are strictly increasing, and a second pass reproduces them.
#include <cstdint>
#include <cstdlib>
#include <vector>

#include "cdc.h"

static std::vector<uint64_t> cuts_of(const uint8_t* data, size_t size, uint64_t mn, uint64_t av, uint64_t mx) {
    CdcCutter cutter(mn, av, mx, size);
    std::vector<uint64_t> cuts;
    for (size_t i = 0; i < size; i++)
        if (cutter.feed(data[i])) cuts.push_back(cutter.pos);
    return cuts;
}

extern "C" int LLVMFuzzerTestOneInput(const uint8_t* data, size_t size) {
    if (size < 3) return 0;
    const uint64_t mn = (data[0] % 32) + 1;
    const uint64_t av = mn + data[1] % 64;
    const uint64_t mx = av + data[2] % 128;
    const uint8_t* body = data + 3;
    const size_t n = size - 3;

    const std::vector<uint64_t> cuts = cuts_of(body, n, mn, av, mx);
    if (cuts != cuts_of(body, n, mn, av, mx)) abort();

    uint64_t prev = 0;
    for (uint64_t c : cuts) {
        if (c <= prev || c > n) abort();
        if (c - prev < mn || c - prev > mx) abort();
        prev = c;
    }
    // The final chunk absorbs the remainder, since no cut may leave less than min behind: it is below max + min.
    if (n - prev >= mx + mn) abort();
    return 0;
}
