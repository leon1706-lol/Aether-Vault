// Windows names as the index writes them. Include only where <windows.h> is available.
#pragma once

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

#include <algorithm>
#include <cwchar>
#include <string>
#include <string_view>

namespace avwin {

// UTF-8 with '/' between the names; false for what only Python understands (a stream, a broken name).
inline bool to_path(const wchar_t* from, std::string& out) {
    const int length = static_cast<int>(std::wcslen(from));
    out.clear();
    if (!length) return true;
    if (std::wmemchr(from, L':', static_cast<size_t>(length))) return false;
    const int size = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, from, length, nullptr, 0, nullptr, nullptr);
    if (size <= 0) return false;
    out.resize(static_cast<size_t>(size));
    if (WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, from, length, &out[0], size, nullptr, nullptr) != size) return false;
    std::replace(out.begin(), out.end(), '\\', '/');
    return true;
}

// False for bytes that are not UTF-8.
inline bool from_utf8(std::string_view bytes, std::wstring& out) {
    out.clear();
    if (bytes.empty()) return true;
    const int length = static_cast<int>(bytes.size());
    const int size = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(), length, nullptr, 0);
    if (size <= 0) return false;
    out.resize(static_cast<size_t>(size));
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(), length, &out[0], size) == size;
}

}  // namespace avwin
#endif
