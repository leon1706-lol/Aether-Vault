#pragma once
// The content-defined-chunking cut decision, shared by src/core.cpp (both staging paths) and the libFuzzer harness in fuzz/cpp/.
// Formally modeled in formal/AetherVaultFormal/Cdc.lean; changing it changes chunk boundaries, hence dedup and object ids.
#include <array>
#include <cstdint>

// Deterministic 256-entry gear table (splitmix64 from a fixed seed). The exact values
// don't matter — only that they're stable across machines and versions, since chunk
// boundaries (and therefore chunk hashes) must reproduce identically for dedup to work.
inline std::array<uint64_t, 256> make_gear_table() {
    std::array<uint64_t, 256> table{};
    uint64_t state = 0x9E3779B97F4A7C15ULL;
    for (auto& v : table) {
        state += 0x9E3779B97F4A7C15ULL;
        uint64_t z = state;
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
        v = z ^ (z >> 31);
    }
    return table;
}

// V1.6.0 (WS4.1): the content-defined-chunking cut-point decision, extracted out of
// chunk_and_hash_file_core's own Pass 1 so `stage_cdc_core` (below) can share the EXACT
// same boundary logic byte-for-byte instead of a second, hand-copied implementation that
// could silently drift from the original -- two chunkers disagreeing on where a cut falls
// would mean the fused and legacy paths produce different objects for the same file, which
// is exactly the class of bug the "one implementation" rule exists to make structurally
// impossible. `chunk_and_hash_file_core` itself is refactored to use this same struct
// (see below) -- it is not just a copy sitting next to the original.
struct CdcCutter {
    uint64_t mask;
    uint64_t min_chunk;
    uint64_t max_chunk;
    uint64_t file_size;
    uint64_t last_valid_cut_pos;
    uint64_t hash = 0;
    uint64_t chunk_start = 0;
    uint64_t pos = 0;

    CdcCutter(uint64_t min_c, uint64_t avg_c, uint64_t max_c, uint64_t fsize)
        : min_chunk(min_c), max_chunk(max_c), file_size(fsize) {
        uint64_t pow2 = 1;
        while (pow2 * 2 <= avg_c) pow2 *= 2;
        mask = pow2 - 1;
        last_valid_cut_pos = (file_size > min_chunk) ? file_size - min_chunk : 0;
    }

    // Feed one byte. Returns true exactly when a cut boundary falls immediately after this
    // byte (i.e. `pos`, already advanced, is the offset of the NEXT chunk's first byte).
    bool feed(uint8_t byte) {
        static const std::array<uint64_t, 256> GEAR = make_gear_table();
        hash = (hash << 1) + GEAR[byte];
        pos++;
        uint64_t size_so_far = pos - chunk_start;
        bool enough_left_after_cut = (file_size - pos >= min_chunk);
        bool boundary = ((hash & mask) == 0) && (size_so_far >= min_chunk) && (size_so_far < max_chunk);
        bool overflow = size_so_far >= max_chunk;
        bool last_chance = (pos == last_valid_cut_pos) && (size_so_far >= min_chunk) &&
                           (size_so_far + min_chunk > max_chunk);
        if ((boundary || overflow || last_chance) && enough_left_after_cut && pos < file_size) {
            chunk_start = pos;
            hash = 0;
            return true;
        }
        return false;
    }
};
