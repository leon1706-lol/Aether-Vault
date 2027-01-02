// Text between UTF-8 and the wide form Windows uses. Shared by the engine, the launcher and AV Driver, whose sdist
// carries a copy (packaging/aether-vault-driver/setup.py). Include only where <windows.h> is available.
#pragma once

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <string>
#include <string_view>

namespace avtext {

// `strict`: false for bytes that are not UTF-8. Otherwise they become U+FFFD.
inline bool widen(std::string_view bytes, std::wstring& out, bool strict = true) {
    out.clear();
    if (bytes.empty()) return true;
    const int length = static_cast<int>(bytes.size());
    const DWORD flags = strict ? MB_ERR_INVALID_CHARS : 0;
    const int size = MultiByteToWideChar(CP_UTF8, flags, bytes.data(), length, nullptr, 0);
    if (size <= 0) return false;
    out.resize(static_cast<size_t>(size));
    return MultiByteToWideChar(CP_UTF8, flags, bytes.data(), length, &out[0], size) == size;
}

// `strict`: false for a name with half a surrogate pair, which Windows allows and UTF-8 does not.
inline bool narrow(std::wstring_view text, std::string& out, bool strict = true) {
    out.clear();
    if (text.empty()) return true;
    const int length = static_cast<int>(text.size());
    const DWORD flags = strict ? WC_ERR_INVALID_CHARS : 0;
    const int size = WideCharToMultiByte(CP_UTF8, flags, text.data(), length, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return false;
    out.resize(static_cast<size_t>(size));
    return WideCharToMultiByte(CP_UTF8, flags, text.data(), length, &out[0], size, nullptr, nullptr) == size;
}

// For text that is already known to be good, or where a replacement character is acceptable.
inline std::wstring wide(std::string_view bytes) {
    std::wstring out;
    widen(bytes, out, false);
    return out;
}

inline std::string utf8(std::wstring_view text) {
    std::string out;
    narrow(text, out, false);
    return out;
}

}  // namespace avtext
#endif
