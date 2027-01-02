// Windows names as the index writes them. Include only where <windows.h> is available.
#pragma once

#ifdef _WIN32
#include <algorithm>
#include <cwchar>
#include <string>
#include <string_view>

#include "win_text.h"  // src/common, shared with the engine

namespace avwin {

// UTF-8 with '/' between the names; false for what only Python understands (a stream, a broken name).
inline bool to_path(const wchar_t* from, std::string& out) {
    out.clear();
    if (std::wcschr(from, L':') || !avtext::narrow(from, out)) return false;
    std::replace(out.begin(), out.end(), '\\', '/');
    return true;
}

// False for bytes that are not UTF-8.
inline bool from_utf8(std::string_view bytes, std::wstring& out) { return avtext::widen(bytes, out); }

}  // namespace avwin
#endif
