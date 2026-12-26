// The compiled read planner, apart from the module so that fuzz/cpp/readplan_fuzz.cpp runs the same code.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <vector>

struct Step {
    size_t index;
    uint64_t at;
    uint32_t count;
};

// The parts of armed segments (sorted, not overlapping) that hold [offset, offset+length) of a file of `size` bytes;
// false when a byte of it is in none of them. The same rule as `rules/fastpath.py`.
template <typename Segments>
bool plan(const Segments& segments, uint64_t size, uint64_t offset, uint64_t length, std::vector<Step>& steps) {
    if (offset >= size) return true;
    uint64_t end = offset + std::min(length, size - offset);
    auto next = std::upper_bound(segments.begin(), segments.end(), offset,
                                 [](uint64_t at, const auto& s) { return at < s.start; });
    size_t i = next == segments.begin() ? 0 : static_cast<size_t>(next - segments.begin()) - 1;
    while (offset < end) {
        if (i >= segments.size()) return false;
        const auto& s = segments[i];
        if (offset < s.start || offset >= s.start + s.length) return false;
        const uint64_t count = std::min(end, s.start + s.length) - offset;
        steps.push_back({i, offset - s.start, static_cast<uint32_t>(count)});
        offset += count, ++i;
    }
    return true;
}
