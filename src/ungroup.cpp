#include "ungroup.h"

#include <cstring>

#if defined(__x86_64__) || defined(_M_X64)
#define AV_UNGROUP_X86 1
#include <immintrin.h>
#if defined(_MSC_VER)
#include <intrin.h>
#define AV_TARGET_AVX2
#else
#define AV_TARGET_AVX2 __attribute__((target("avx2")))
#endif
#elif defined(__aarch64__) || defined(_M_ARM64)
#define AV_UNGROUP_NEON 1
#if defined(_MSC_VER)
#include <arm64_neon.h>
#else
#include <arm_neon.h>
#endif
#endif

namespace {

// Where each lane starts in the grouped block: the first `n % stride` lanes hold one byte more.
void lane_starts(size_t n, unsigned stride, size_t* starts) {
    size_t at = 0;
    for (unsigned lane = 0; lane < stride; ++lane) {
        starts[lane] = at;
        at += n / stride + (lane < n % stride ? 1 : 0);
    }
}

// Positions `from` .. n-1 of the output, one byte at a time.
void scalar_from(const uint8_t* in, uint8_t* out, size_t n, unsigned stride, const size_t* starts, size_t from) {
    for (size_t at = from; at < n; ++at) out[at] = in[starts[at % stride] + at / stride];
}

#if AV_UNGROUP_X86
// How many whole groups per lane the vector loop handled.
size_t sse2(const uint8_t* in, uint8_t* out, size_t groups, unsigned stride, const size_t* starts) {
    size_t i = 0;
    auto load = [&](unsigned lane) { return _mm_loadu_si128(reinterpret_cast<const __m128i*>(in + starts[lane] + i)); };
    auto store = [&](size_t at, __m128i v) { _mm_storeu_si128(reinterpret_cast<__m128i*>(out + at), v); };
    for (; i + 16 <= groups; i += 16) {
        if (stride == 2) {
            const __m128i a = load(0), b = load(1);
            store(2 * i, _mm_unpacklo_epi8(a, b));
            store(2 * i + 16, _mm_unpackhi_epi8(a, b));
        } else {
            const __m128i a = load(0), b = load(1), c = load(2), d = load(3);
            const __m128i ab0 = _mm_unpacklo_epi8(a, b), ab1 = _mm_unpackhi_epi8(a, b);
            const __m128i cd0 = _mm_unpacklo_epi8(c, d), cd1 = _mm_unpackhi_epi8(c, d);
            store(4 * i, _mm_unpacklo_epi16(ab0, cd0));
            store(4 * i + 16, _mm_unpackhi_epi16(ab0, cd0));
            store(4 * i + 32, _mm_unpacklo_epi16(ab1, cd1));
            store(4 * i + 48, _mm_unpackhi_epi16(ab1, cd1));
        }
    }
    return i;
}

// AVX2 unpacks inside each 128-bit half, so the halves are put back in order with permutes.
AV_TARGET_AVX2 size_t avx2(const uint8_t* in, uint8_t* out, size_t groups, unsigned stride, const size_t* starts) {
    size_t i = 0;
    for (; i + 32 <= groups; i += 32) {
        const __m256i a = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(in + starts[0] + i));
        const __m256i b = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(in + starts[1] + i));
        __m256i* to = reinterpret_cast<__m256i*>(out + stride * i);
        const __m256i ab0 = _mm256_unpacklo_epi8(a, b), ab1 = _mm256_unpackhi_epi8(a, b);
        if (stride == 2) {
            _mm256_storeu_si256(to, _mm256_permute2x128_si256(ab0, ab1, 0x20));
            _mm256_storeu_si256(to + 1, _mm256_permute2x128_si256(ab0, ab1, 0x31));
        } else {
            const __m256i c = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(in + starts[2] + i));
            const __m256i d = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(in + starts[3] + i));
            const __m256i cd0 = _mm256_unpacklo_epi8(c, d), cd1 = _mm256_unpackhi_epi8(c, d);
            const __m256i q0 = _mm256_unpacklo_epi16(ab0, cd0), q1 = _mm256_unpackhi_epi16(ab0, cd0);
            const __m256i q2 = _mm256_unpacklo_epi16(ab1, cd1), q3 = _mm256_unpackhi_epi16(ab1, cd1);
            _mm256_storeu_si256(to, _mm256_permute2x128_si256(q0, q1, 0x20));
            _mm256_storeu_si256(to + 1, _mm256_permute2x128_si256(q2, q3, 0x20));
            _mm256_storeu_si256(to + 2, _mm256_permute2x128_si256(q0, q1, 0x31));
            _mm256_storeu_si256(to + 3, _mm256_permute2x128_si256(q2, q3, 0x31));
        }
    }
    return i;
}

bool has_avx2() {
#if defined(_MSC_VER)
    int regs[4];
    __cpuid(regs, 1);
    if (!(regs[2] & (1 << 27)) || (_xgetbv(0) & 6) != 6) return false;  // the system must save the wide registers
    __cpuidex(regs, 7, 0);
    return (regs[1] & (1 << 5)) != 0;
#else
    return __builtin_cpu_supports("avx2");
#endif
}
#endif

#if AV_UNGROUP_NEON
// NEON has interleaving stores, which are exactly this operation.
size_t neon(const uint8_t* in, uint8_t* out, size_t groups, unsigned stride, const size_t* starts) {
    size_t i = 0;
    for (; i + 16 <= groups; i += 16) {
        if (stride == 2) {
            const uint8x16x2_t v = {{vld1q_u8(in + starts[0] + i), vld1q_u8(in + starts[1] + i)}};
            vst2q_u8(out + 2 * i, v);
        } else {
            const uint8x16x4_t v = {{vld1q_u8(in + starts[0] + i), vld1q_u8(in + starts[1] + i), vld1q_u8(in + starts[2] + i),
                                     vld1q_u8(in + starts[3] + i)}};
            vst4q_u8(out + 4 * i, v);
        }
    }
    return i;
}
#endif

}  // namespace

const char* av_ungroup_backend() {
#if AV_UNGROUP_X86
    static const char* chosen = has_avx2() ? "avx2" : "sse2";
    return chosen;
#elif AV_UNGROUP_NEON
    return "neon";
#else
    return "scalar";  // GCOVR_EXCL_LINE other processor families
#endif
}

bool av_ungroup(const uint8_t* in, uint8_t* out, size_t n, unsigned stride, const char* backend) {
    const char* use = std::strcmp(backend, "auto") == 0 ? av_ungroup_backend() : backend;
    size_t (*vector_loop)(const uint8_t*, uint8_t*, size_t, unsigned, const size_t*) = nullptr;
    if (std::strcmp(use, "scalar") != 0) {
#if AV_UNGROUP_X86
        if (std::strcmp(use, "sse2") == 0) vector_loop = sse2;
        else if (std::strcmp(use, "avx2") == 0 && has_avx2()) vector_loop = avx2;
#elif AV_UNGROUP_NEON
        if (std::strcmp(use, "neon") == 0) vector_loop = neon;
#endif
        if (!vector_loop) return false;
    }
    if (stride <= 1) {
        if (n) std::memcpy(out, in, n);
        return true;
    }
    size_t starts[256];
    if (stride > 256) return false;
    lane_starts(n, stride, starts);
    size_t done = 0;
    if (vector_loop && (stride == 2 || stride == 4)) done = vector_loop(in, out, n / stride, stride, starts);
    scalar_from(in, out, n, stride, starts, done * stride);
    return true;
}
