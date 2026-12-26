#pragma once
#include <cstddef>
#include <cstdint>

// The inverse of `objcodec.group`: `n` bytes stored lane by lane (all bytes at positions 0, s, 2s, ..., then 1, s+1, ...)
// back into their order. Modelled in `formal/AetherVaultFormal/ObjectCodec.lean`.
//
// `backend` is "auto", "scalar", "sse2", "avx2" or "neon"; returns false when this build or processor lacks it.
bool av_ungroup(const uint8_t* in, uint8_t* out, size_t n, unsigned stride, const char* backend);
const char* av_ungroup_backend();
