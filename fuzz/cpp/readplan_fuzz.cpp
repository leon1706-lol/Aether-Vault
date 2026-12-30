// libFuzzer harness for the Driver's read planner: a plan covers exactly the asked bytes, or is refused because one is missing.
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <vector>

#include "../../packaging/aether-vault-driver/native/src/core/readplan.h"

struct Segment {
    uint64_t start, length;
};

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size < 8) return 0;
    uint16_t file = 0, offset = 0, length = 0, first = 0;
    std::memcpy(&file, data, 2);
    std::memcpy(&offset, data + 2, 2);
    std::memcpy(&length, data + 4, 2);
    std::memcpy(&first, data + 6, 2);
    std::vector<Segment> segments;  // sorted and apart, as the module arms them; a zero gap makes neighbours
    uint64_t at = first % 64;
    for (size_t i = 8; i + 1 < size; i += 2) {
        at += data[i] % 4 ? 0 : data[i];
        const uint64_t count = 1 + data[i + 1];
        segments.push_back({at, count});
        at += count;
    }
    std::vector<uint8_t> present(at, 0);
    for (const Segment &s : segments) std::memset(present.data() + s.start, 1, s.length);

    const uint64_t end = offset >= file ? offset : offset + std::min<uint64_t>(length, file - offset);
    bool whole = true;
    for (uint64_t byte = offset; byte < end; ++byte) whole = whole && byte < present.size() && present[byte];

    std::vector<Step> steps;
    if (plan(segments, file, offset, length, steps) != whole) abort();
    if (!whole) return 0;
    uint64_t next = offset;
    for (const Step &step : steps) {
        if (step.index >= segments.size() || step.count == 0) abort();
        const Segment &s = segments[step.index];
        if (s.start + step.at != next || step.at + step.count > s.length) abort();
        next += step.count;
    }
    if (next != end) abort();
    return 0;
}
