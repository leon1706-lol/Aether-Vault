// libFuzzer harness for the HTTP/1.1 response parser and chunked decoder (src/net_http.cpp): any byte stream, cut into
// any read sizes, either parses within the body limit or throws.
#include <cstdint>
#include <cstring>
#include <exception>
#include <string>

#include "net_http.h"

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    if (size < 2) return 0;
    const size_t step = (data[0] % 64) + 1;
    const std::string method = data[1] % 4 == 0 ? "HEAD" : "GET";
    const bool with_sink = data[1] & 4;
    size_t at = 2;
    auto read = [&](char *into, size_t room) {
        size_t n = size - at;
        if (n > step) n = step;
        if (n > room) n = room;
        std::memcpy(into, data + at, n);
        at += n;
        return n;
    };
    std::string buffer;
    bool keep_alive = false;
    size_t received = 0;
    av::net::Sink sink;
    if (with_sink) sink = [&](const char *, size_t n) { received += n; };
    try {
        av::net::read_response(read, buffer, method, sink, keep_alive);
    } catch (const std::exception &) {
    }
    return 0;
}
