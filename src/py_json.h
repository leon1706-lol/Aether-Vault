// JSON text exactly as Python's `json.dumps` writes it (ensure_ascii, same float repr), so files written by the
// native launcher are byte-identical to the ones the Python path writes.
#pragma once

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>
#include <string>

#include "json.hpp"

namespace av::pyjson {

using Json = nlohmann::ordered_json;  // keeps the key order, as a Python dict does

enum class Style { Compact, Spaced, Indent2 };

inline void append_string(std::string &out, const std::string &text) {
    out += '"';
    auto hex = [&](unsigned value) {
        char buffer[8];
        std::snprintf(buffer, sizeof buffer, "\\u%04x", value);
        out += buffer;
    };
    for (std::size_t i = 0; i < text.size();) {
        unsigned char c = (unsigned char)text[i];
        if (c < 0x80) {
            if (c == '"') out += "\\\"";
            else if (c == '\\') out += "\\\\";
            else if (c == '\n') out += "\\n";
            else if (c == '\r') out += "\\r";
            else if (c == '\t') out += "\\t";
            else if (c == '\b') out += "\\b";
            else if (c == '\f') out += "\\f";
            else if (c < 0x20 || c == 0x7F) hex(c);
            else out += (char)c;
            ++i;
            continue;
        }
        int length = c >= 0xF0 ? 4 : c >= 0xE0 ? 3 : 2;
        if (c < 0xC2 || c > 0xF4 || i + length > text.size()) throw std::runtime_error("invalid UTF-8");
        unsigned code = c & (0xFF >> (length + 1));
        for (int k = 1; k < length; ++k) {
            unsigned char next = (unsigned char)text[i + k];
            if ((next & 0xC0) != 0x80) throw std::runtime_error("invalid UTF-8");
            code = (code << 6) | (next & 0x3F);
        }
        i += length;
        if (code >= 0x10000) {
            code -= 0x10000;
            hex(0xD800 + (code >> 10));
            hex(0xDC00 + (code & 0x3FF));
        } else {
            hex(code);
        }
    }
    out += '"';
}

// `float.__repr__`: the shortest digits that round-trip, scientific below 1e-4 and from 1e16.
inline std::string float_repr(double value) {
    if (std::isnan(value)) return "NaN";
    if (std::isinf(value)) return value > 0 ? "Infinity" : "-Infinity";
    double size = std::fabs(value);
    char buffer[40];
    std::string digits;
    int exponent = 0;
    for (int precision = 0; precision <= 16; ++precision) {
        std::snprintf(buffer, sizeof buffer, "%.*e", precision, size);
        const char *e = std::strchr(buffer, 'e');
        unsigned long long mantissa = 0;
        for (const char *c = buffer; c != e; ++c)
            if (*c != '.') mantissa = mantissa * 10 + (unsigned)(*c - '0');
        int scale = std::atoi(e + 1) - precision;
        // At a power of two the nearest number of this length may not read back while its neighbour does.
        for (unsigned long long candidate : {mantissa, mantissa + 1, mantissa - 1}) {
            std::snprintf(buffer, sizeof buffer, "%llue%d", candidate, scale);
            if (std::strtod(buffer, nullptr) != size) continue;
            digits = std::to_string(candidate);
            exponent = scale + (int)digits.size() - 1;
            break;
        }
        if (!digits.empty()) break;
    }
    std::string sign = std::signbit(value) ? "-" : "";
    while (digits.size() > 1 && digits.back() == '0') digits.pop_back();
    if (exponent < -4 || exponent >= 16) {
        std::string mantissa = digits.substr(0, 1);
        if (digits.size() > 1) mantissa += "." + digits.substr(1);
        std::snprintf(buffer, sizeof buffer, "e%c%02d", exponent < 0 ? '-' : '+', std::abs(exponent));
        return sign + mantissa + buffer;
    }
    if (exponent < 0) return sign + "0." + std::string((std::size_t)(-exponent - 1), '0') + digits;
    std::size_t whole = (std::size_t)exponent + 1;
    if (digits.size() <= whole) return sign + digits + std::string(whole - digits.size(), '0') + ".0";
    return sign + digits.substr(0, whole) + "." + digits.substr(whole);
}

inline void append(std::string &out, const Json &value, Style style, int depth) {
    auto newline = [&](int level) {
        if (style == Style::Indent2) out += "\n" + std::string((std::size_t)level * 2, ' ');
    };
    if (depth > 200) throw std::runtime_error("JSON nested too deeply");
    if (value.is_object() || value.is_array()) {
        bool object = value.is_object();
        out += object ? '{' : '[';
        bool first = true;
        for (auto it = value.begin(); it != value.end(); ++it) {
            if (!first) out += style == Style::Spaced ? ", " : ",";
            first = false;
            newline(depth + 1);
            if (object) {
                append_string(out, it.key());
                out += style == Style::Compact ? ":" : ": ";
            }
            append(out, it.value(), style, depth + 1);
        }
        if (!first) newline(depth);
        out += object ? '}' : ']';
    } else if (value.is_string()) {
        append_string(out, value.get_ref<const std::string &>());
    } else if (value.is_boolean()) {
        out += value.get<bool>() ? "true" : "false";
    } else if (value.is_number_unsigned()) {
        out += std::to_string(value.get<unsigned long long>());
    } else if (value.is_number_integer()) {
        out += std::to_string(value.get<long long>());
    } else if (value.is_number_float()) {
        out += float_repr(value.get<double>());
    } else {
        out += "null";
    }
}

inline std::string dump(const Json &value, Style style) {
    std::string out;
    append(out, value, style, 0);
    return out;
}

}  // namespace av::pyjson
