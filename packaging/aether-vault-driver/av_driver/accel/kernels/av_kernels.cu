// AV Driver's GPU kernels, one source for NVIDIA and AMD.
//
// NVIDIA: compiled to PTX by `scripts/build_gpu_kernels.py` (clang, no CUDA toolkit), committed with its checksum; the graphics
// driver compiles it for the card. AMD: compiled on the machine with hipRTC from this file.
//
// Every kernel has a CPU twin in `av_driver/accel/twins.py`, is bounds-checked against the lengths it is given, and is
// launched in pieces small enough to stay far below a tenth of a second.

#ifdef __HIPCC_RTC__
#define AV_TID (threadIdx.x)
#define AV_NTID (blockDim.x)
#define AV_CTAID (blockIdx.x)
#else
#define __global__ __attribute__((global))
#define __device__ __attribute__((device))
#define __constant__ __attribute__((constant))
#define AV_TID ((unsigned)__nvvm_read_ptx_sreg_tid_x())
#define AV_NTID ((unsigned)__nvvm_read_ptx_sreg_ntid_x())
#define AV_CTAID ((unsigned)__nvvm_read_ptx_sreg_ctaid_x())
#endif

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;

#define AV_INDEX ((u64)AV_CTAID * AV_NTID + AV_TID)

// -- SHA-256 of many blocks of one buffer ------------------------------------------------------------------------

__constant__ u32 K[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u};

__device__ static inline u32 rotr(u32 x, u32 n) { return (x >> n) | (x << (32 - n)); }

__device__ static void compress(u32 *state, const u8 *chunk) {
    u32 w[64];
    for (int i = 0; i < 16; ++i)
        w[i] = ((u32)chunk[4 * i] << 24) | ((u32)chunk[4 * i + 1] << 16) | ((u32)chunk[4 * i + 2] << 8) | chunk[4 * i + 3];
    for (int i = 16; i < 64; ++i) {
        u32 s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
        u32 s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    u32 a = state[0], b = state[1], c = state[2], d = state[3], e = state[4], f = state[5], g = state[6], h = state[7];
    for (int i = 0; i < 64; ++i) {
        u32 t1 = h + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
        u32 t2 = (rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    state[0] += a; state[1] += b; state[2] += c; state[3] += d;
    state[4] += e; state[5] += f; state[6] += g; state[7] += h;
}

// Digest i (32 bytes at out + 32 i) is the SHA-256 of data[i * block, min((i+1) * block, total)).
extern "C" __global__ void av_sha256_blocks(const u8 *data, u64 total, u64 block, u64 count, u8 *out) {
    u64 i = AV_INDEX;
    if (i >= count) return;
    u64 from = i * block, to = from + block < total ? from + block : total;
    u64 length = to > from ? to - from : 0;
    u32 state[8] = {0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au, 0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    u64 at = 0;
    for (; at + 64 <= length; at += 64) compress(state, data + from + at);
    u8 tail[128];
    u32 rest = (u32)(length - at);
    for (u32 k = 0; k < 128; ++k) tail[k] = k < rest ? data[from + at + k] : 0;
    tail[rest] = 0x80;
    u32 size = rest < 56 ? 64 : 128;
    u64 bits = length * 8;
    for (int k = 0; k < 8; ++k) tail[size - 1 - k] = (u8)(bits >> (8 * k));
    compress(state, tail);
    if (size == 128) compress(state, tail + 64);
    for (int k = 0; k < 8; ++k) {
        out[32 * i + 4 * k] = (u8)(state[k] >> 24);
        out[32 * i + 4 * k + 1] = (u8)(state[k] >> 16);
        out[32 * i + 4 * k + 2] = (u8)(state[k] >> 8);
        out[32 * i + 4 * k + 3] = (u8)state[k];
    }
}

// -- byte ungrouping (the inverse of `objcodec.group`) -----------------------------------------------------------

// `first` is the first output position of this launch; positions below `n` are written.
extern "C" __global__ void av_ungroup(const u8 *in, u8 *out, u64 n, u32 stride, u64 first) {
    u64 at = first + AV_INDEX;
    if (at >= n || stride == 0) return;
    u64 lane = at % stride, extra = n % stride;
    u64 start = lane * (n / stride) + (lane < extra ? lane : extra);
    out[at] = in[start + at / stride];
}

// -- type conversion: round to nearest even, NaN and infinity kept ------------------------------------------------

union Bits { float f; u32 u; };

__device__ static inline u16 half_from_float(u32 x) {
    u32 sign = (x >> 16) & 0x8000u, exp = (x >> 23) & 0xffu, mant = x & 0x7fffffu;
    if (exp == 0xffu) return (u16)(sign | 0x7c00u | (mant ? 0x200u | (mant >> 13) : 0));
    int e = (int)exp - 127 + 15;
    if (e >= 31) return (u16)(sign | 0x7c00u);
    if (e <= 0) {
        if (e < -10) return (u16)sign;
        mant |= 0x800000u;
        u32 shift = (u32)(14 - e), half = mant >> shift, rem = mant & ((1u << shift) - 1), mid = 1u << (shift - 1);
        return (u16)(sign | (half + (rem > mid || (rem == mid && (half & 1)))));
    }
    u32 half = ((u32)e << 10) | (mant >> 13), rem = mant & 0x1fffu;
    return (u16)(sign | (half + (rem > 0x1000u || (rem == 0x1000u && (half & 1)))));
}

__device__ static inline u32 float_from_half(u16 h) {
    u32 sign = (u32)(h & 0x8000u) << 16, exp = (h >> 10) & 0x1fu, mant = h & 0x3ffu;
    if (exp == 31) return sign | 0x7f800000u | (mant << 13);
    if (exp == 0) {
        if (!mant) return sign;
        int e = -1;
        do { ++e; mant <<= 1; } while (!(mant & 0x400u));
        return sign | ((u32)(127 - 15 - e) << 23) | ((mant & 0x3ffu) << 13);
    }
    return sign | ((exp + 112) << 23) | (mant << 13);
}

__device__ static inline u16 bfloat_from_float(u32 x) {
    if ((x & 0x7f800000u) == 0x7f800000u && (x & 0x7fffffu)) return (u16)((x >> 16) | 0x40u);
    u32 top = x >> 16, rem = x & 0xffffu;
    return (u16)(top + (rem > 0x8000u || (rem == 0x8000u && (top & 1))));
}

// 0 F32->F16, 1 F32->BF16, 2 F16->F32, 3 BF16->F32, 4 F32->I8 (divided by `scale`), 5 I8->F32 (times `scale`)
extern "C" __global__ void av_convert(const void *in, void *out, u64 count, u32 kind, float scale, u64 first) {
    u64 i = first + AV_INDEX;
    if (i >= count) return;
    Bits v;
    if (kind == 0) ((u16 *)out)[i] = half_from_float(((const u32 *)in)[i]);
    else if (kind == 1) ((u16 *)out)[i] = bfloat_from_float(((const u32 *)in)[i]);
    else if (kind == 2) ((u32 *)out)[i] = float_from_half(((const u16 *)in)[i]);
    else if (kind == 3) ((u32 *)out)[i] = (u32)((const u16 *)in)[i] << 16;
    else if (kind == 4) {
        v.f = ((const float *)in)[i] / scale;
        float x = v.f;
        int r = 0;
        if (x != x) r = 0;
        else if (x >= 127.0f) r = 127;
        else if (x <= -128.0f) r = -128;
        else {
            r = (int)x;  // toward zero
            float d = x - (float)r;
            if (d > 0.5f || (d == 0.5f && (r & 1))) ++r;
            else if (d < -0.5f || (d == -0.5f && (r & 1))) --r;
        }
        ((signed char *)out)[i] = (signed char)r;
    } else if (kind == 5) {
        ((float *)out)[i] = (float)((const signed char *)in)[i] * scale;
    }
}

// out = (in - mean) / std, in float32
extern "C" __global__ void av_normalize(const float *in, float *out, u64 count, float mean, float std, u64 first) {
    u64 i = first + AV_INDEX;
    if (i >= count) return;
    out[i] = (in[i] - mean) / std;
}

// Adds the number of differing bytes to *differences.
extern "C" __global__ void av_compare(const u8 *a, const u8 *b, u64 n, u32 *differences, u64 first) {
    u64 i = first + AV_INDEX;
    if (i >= n || a[i] == b[i]) return;
#ifdef __HIPCC_RTC__
    atomicAdd(differences, 1u);
#else
    __atomic_fetch_add(differences, 1u, __ATOMIC_RELAXED);
#endif
}
