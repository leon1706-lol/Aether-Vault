// zlib-stream decompression (RFC 1950/1951) with a size cap, for the registry's compressed commit payloads. The
// launcher links no zlib. Every malformed input throws.
#pragma once

#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <string>

namespace av::inflate {

struct Bits {
    const unsigned char *data;
    std::size_t size, at = 0;
    std::uint32_t buffer = 0;
    int have = 0;
    std::uint32_t take(int count) {
        while (have < count) {
            if (at >= size) throw std::runtime_error("truncated compressed data");
            buffer |= (std::uint32_t)data[at++] << have;
            have += 8;
        }
        std::uint32_t value = buffer & ((1u << count) - 1);
        buffer >>= count;
        have -= count;
        return value;
    }
};

// Canonical Huffman code: how many codes per length, then the symbols in order.
struct Code {
    short count[16] = {0};
    short symbol[320] = {0};
    // As zlib does, refuses a code that leaves bit patterns unused, except a lone one-bit literal or distance code.
    void build(const unsigned char *lengths, int n, bool complete = false) {
        for (short &c : count) c = 0;
        for (int i = 0; i < n; ++i) ++count[lengths[i]];
        int left = 1;
        for (int bits = 1; bits < 16; ++bits) {
            left = (left << 1) - count[bits];
            if (left < 0) throw std::runtime_error("over-subscribed code");
        }
        int longest = 15;
        while (longest > 0 && count[longest] == 0) --longest;
        if (left > 0 && longest > 0 && (complete || longest != 1)) throw std::runtime_error("incomplete code");
        short offset[16] = {0};
        for (int bits = 1; bits < 15; ++bits) offset[bits + 1] = (short)(offset[bits] + count[bits]);
        for (int i = 0; i < n; ++i)
            if (lengths[i]) symbol[offset[lengths[i]]++] = (short)i;
        count[0] = 0;
    }
    int decode(Bits &in) const {
        int code = 0, first = 0, index = 0;
        for (int bits = 1; bits < 16; ++bits) {
            code |= (int)in.take(1);
            int n = count[bits];
            if (code - n < first) return symbol[index + (code - first)];
            index += n;
            first = (first + n) << 1;
            code <<= 1;
        }
        throw std::runtime_error("bad code");
    }
};

inline std::string zlib_inflate(const std::string &input, std::size_t max_output) {
    if (input.size() < 6) throw std::runtime_error("truncated compressed data");
    const unsigned char *data = (const unsigned char *)input.data();
    if ((data[0] & 0x0F) != 8 || (data[0] >> 4) > 7 || ((data[0] << 8) | data[1]) % 31 != 0 || (data[1] & 0x20))
        throw std::runtime_error("not a zlib stream");
    Bits in{data + 2, input.size() - 2};
    std::string out;
    auto emit = [&](char c) {
        if (out.size() >= max_output) throw std::runtime_error("decompressed data too large");
        out += c;
    };
    static const short kLengthBase[29] = {3,  4,  5,  6,  7,  8,  9,  10, 11,  13,  15,  17,  19,  23, 27,
                                          31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
    static const short kLengthExtra[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2,
                                           2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
    static const int kDistanceBase[30] = {1,    2,    3,    4,    5,    7,    9,    13,    17,    25,
                                          33,   49,   65,   97,   129,  193,  257,  385,   513,   769,
                                          1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
    static const short kDistanceExtra[30] = {0, 0, 0, 0, 1, 1, 2,  2,  3,  3,  4,  4,  5,  5,  6,
                                             6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13};
    for (bool last = false; !last;) {
        last = in.take(1) != 0;
        std::uint32_t type = in.take(2);
        if (type == 0) {
            in.take(in.have % 8);
            std::uint32_t length = in.take(16), check = in.take(16);
            if ((length ^ 0xFFFF) != check) throw std::runtime_error("bad stored block");
            while (length--) emit((char)in.take(8));
            continue;
        }
        if (type == 3) throw std::runtime_error("bad block type");
        Code literals, distances;
        unsigned char lengths[320] = {0};
        if (type == 1) {
            for (int i = 0; i < 288; ++i) lengths[i] = i < 144 ? 8 : i < 256 ? 9 : i < 280 ? 7 : 8;
            literals.build(lengths, 288);
            for (int i = 0; i < 32; ++i) lengths[i] = 5;  // 30 and 31 are refused where a distance is read
            distances.build(lengths, 32);
        } else {
            int nliteral = (int)in.take(5) + 257, ndistance = (int)in.take(5) + 1, ncode = (int)in.take(4) + 4;
            if (nliteral > 286 || ndistance > 30) throw std::runtime_error("bad code counts");
            static const int kOrder[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
            unsigned char meta[19] = {0};
            for (int i = 0; i < ncode; ++i) meta[kOrder[i]] = (unsigned char)in.take(3);
            Code meta_code;
            meta_code.build(meta, 19, true);
            for (int i = 0; i < nliteral + ndistance;) {
                int symbol = meta_code.decode(in);
                if (symbol < 16) {
                    lengths[i++] = (unsigned char)symbol;
                    continue;
                }
                unsigned char value = 0;
                int repeat;
                if (symbol == 16) {
                    if (i == 0) throw std::runtime_error("repeat without a value");
                    value = lengths[i - 1];
                    repeat = 3 + (int)in.take(2);
                } else {
                    repeat = symbol == 17 ? 3 + (int)in.take(3) : 11 + (int)in.take(7);
                }
                if (i + repeat > nliteral + ndistance) throw std::runtime_error("too many code lengths");
                while (repeat--) lengths[i++] = value;
            }
            if (lengths[256] == 0) throw std::runtime_error("no end-of-block code");
            literals.build(lengths, nliteral);
            distances.build(lengths + nliteral, ndistance);
        }
        for (;;) {
            int symbol = literals.decode(in);
            if (symbol == 256) break;
            if (symbol < 256) {
                emit((char)symbol);
                continue;
            }
            symbol -= 257;
            if (symbol >= 29) throw std::runtime_error("bad length code");
            std::size_t length = kLengthBase[symbol] + in.take(kLengthExtra[symbol]);
            int code = distances.decode(in);
            if (code >= 30) throw std::runtime_error("bad distance code");
            std::size_t distance = (std::size_t)kDistanceBase[code] + in.take(kDistanceExtra[code]);
            if (distance > out.size()) throw std::runtime_error("distance before the start");
            while (length--) emit(out[out.size() - distance]);
        }
    }
    std::uint32_t a = 1, b = 0;
    for (unsigned char c : out) {
        a = (a + c) % 65521;
        b = (b + a) % 65521;
    }
    // The checksum follows at the next byte boundary (whole bytes still buffered belong to it).
    std::size_t at = 2 + in.at - (std::size_t)(in.have / 8);
    if (at + 4 != input.size()) throw std::runtime_error("unexpected data after the stream");
    std::uint32_t expected = ((std::uint32_t)data[at] << 24) | ((std::uint32_t)data[at + 1] << 16) |
                             ((std::uint32_t)data[at + 2] << 8) | (std::uint32_t)data[at + 3];
    if (expected != ((b << 16) | a)) throw std::runtime_error("checksum mismatch");
    return out;
}

}  // namespace av::inflate
