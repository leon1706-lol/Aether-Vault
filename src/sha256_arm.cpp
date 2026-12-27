// ARMv8-A cryptographic extension (SHA2) backend. `sha256_pick_backend()` uses it only after its self-test
// gives the known answers on the processor it runs on.
#include "sha256_backend.h"

#if defined(__aarch64__) || defined(_M_ARM64)
#define AV_SHA256_ARM_TARGET 1
#endif

#if AV_SHA256_ARM_TARGET

#if defined(_MSC_VER)
#include <arm64_neon.h>
#include <windows.h>
#define AV_TARGET_SHA2
#else
#include <arm_neon.h>
#if defined(__clang__)
#define AV_TARGET_SHA2 __attribute__((target("sha2")))
#else
// GCC 12 and older declare the SHA-2 intrinsics under `+crypto` only
#define AV_TARGET_SHA2 __attribute__((target("+crypto")))
#endif
#endif

#if defined(_WIN32)
#elif defined(__APPLE__)
#include <sys/sysctl.h>
#else
#include <sys/auxv.h>
#ifndef HWCAP_SHA2
#define HWCAP_SHA2 (1 << 6)
#endif
#endif

namespace {

bool cpu_supports_arm_sha2() {
#if defined(_WIN32)
    return IsProcessorFeaturePresent(PF_ARM_V8_CRYPTO_INSTRUCTIONS_AVAILABLE) != 0;
#elif defined(__APPLE__)
    int supported = 0;
    size_t size = sizeof(supported);
    if (sysctlbyname("hw.optional.arm.FEAT_SHA256", &supported, &size, nullptr, 0) == 0) {
        return supported != 0;
    }
    return true;  // sysctl itself unavailable (older macOS) -- every shipped M-series has it
#else
    unsigned long hwcap = getauxval(AT_HWCAP);
    return (hwcap & HWCAP_SHA2) != 0;
#endif
}

const uint32_t kRounds[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

}  // namespace

bool sha256_arm_supported() { return cpu_supports_arm_sha2(); }

// Sixteen groups of four rounds; `message[i & 3]` is the schedule's window, extended for the first twelve.
AV_TARGET_SHA2 void sha256_blocks_arm(uint32_t* state, const uint8_t* block) {
    uint32x4_t abcd = vld1q_u32(state), efgh = vld1q_u32(state + 4);
    const uint32x4_t abcd_before = abcd, efgh_before = efgh;
    uint32x4_t message[4];
    for (int i = 0; i < 4; ++i) message[i] = vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(block + 16 * i)));
    for (int i = 0; i < 16; ++i) {
        const uint32x4_t words = vaddq_u32(message[i & 3], vld1q_u32(kRounds + 4 * i));
        if (i < 12)
            message[i & 3] = vsha256su1q_u32(vsha256su0q_u32(message[i & 3], message[(i + 1) & 3]), message[(i + 2) & 3],
                                             message[(i + 3) & 3]);
        const uint32x4_t previous = abcd;
        abcd = vsha256hq_u32(abcd, efgh, words);
        efgh = vsha256h2q_u32(efgh, previous, words);
    }
    vst1q_u32(state, vaddq_u32(abcd, abcd_before));
    vst1q_u32(state + 4, vaddq_u32(efgh, efgh_before));
}

#else  // !AV_SHA256_ARM_TARGET -- non-ARM64 build: safe stubs, never selected.

bool sha256_arm_supported() { return false; }
// GCOVR_EXCL_START ARM-only stub; unreachable on x86 builds
void sha256_blocks_arm(uint32_t*, const uint8_t*) {}
// GCOVR_EXCL_STOP

#endif
