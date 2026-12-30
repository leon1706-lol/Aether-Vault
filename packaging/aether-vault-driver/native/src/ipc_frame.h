// The frames of the runtime's protocol (core/ipc.py): a 4-byte big-endian length, then JSON signed with the session secret.
// Needs the repository's SHA-256 (src/sha256.cpp) and the vendored JSON library (src/json.hpp).
#pragma once

#include <cstdint>
#include <string>

#include "json.hpp"
#include "sha256.h"

namespace avframe {

constexpr size_t MAX_FRAME = 8u * 1024u * 1024u;

inline std::string digest(const std::string& data) {
    SHA256 hash;
    hash.update(data);
    const uint8_t* bytes = hash.digest();
    return std::string(reinterpret_cast<const char*>(bytes), 32);  // the hash object owns those bytes
}

inline std::string hmac_hex(const std::string& key, const std::string& message) {
    std::string block = key.size() > 64 ? digest(key) : key;
    block.resize(64, '\0');
    std::string inner(64, '\0'), outer(64, '\0');
    for (int i = 0; i < 64; ++i) {
        inner[i] = static_cast<char>(block[i] ^ 0x36);
        outer[i] = static_cast<char>(block[i] ^ 0x5c);
    }
    const std::string mac = digest(outer + digest(inner + message));
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (unsigned char c : mac) {
        out.push_back(digits[c >> 4]);
        out.push_back(digits[c & 15]);
    }
    return out;
}

inline std::string big_endian(uint32_t value) {
    std::string out;
    for (int shift = 24; shift >= 0; shift -= 8) out.push_back(static_cast<char>((value >> shift) & 0xff));
    return out;
}

inline uint32_t from_big_endian(const std::string& four) {
    uint32_t value = 0;
    for (unsigned char byte : four) value = (value << 8) | byte;
    return value;
}

struct Answer {
    bool signed_ok = false;  // the runtime's signature over this request's id, `ok` and the text
    bool ok = false;
    nlohmann::json payload;  // read only when signed
};

// The answer to request `id`. Throws a std::exception for a body that is not an answer.
inline Answer read_answer(const std::string& body, const std::string& secret, long long id) {
    const nlohmann::json answer = nlohmann::json::parse(body);
    Answer out;
    out.ok = answer.at("ok").get<bool>();
    const std::string text = answer.at("text").get<std::string>();
    const std::string expected = hmac_hex(secret, std::to_string(id) + "\n" + (out.ok ? "1" : "0") + "\n" + text);
    const std::string given = answer.at("mac").get<std::string>();
    unsigned difference = given.size() == expected.size() ? 0u : 1u;
    for (size_t i = 0; i < expected.size() && i < given.size(); ++i)
        difference |= static_cast<unsigned>(expected[i] ^ given[i]);
    out.signed_ok = !difference && answer.at("id").get<long long>() == id;
    if (out.signed_ok) out.payload = nlohmann::json::parse(text);
    return out;
}

}  // namespace avframe
