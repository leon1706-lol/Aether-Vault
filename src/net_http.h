// Minimal HTTP/1.1 client for the native launcher: http and https through the OS TLS stack (WinHTTP on Windows,
// OpenSSL on Linux, Network.framework on macOS). No redirects, no proxies. Every failure throws NetError, and the
// caller then runs the Python path, which reports the real problem.
#pragma once

#include <cstddef>
#include <functional>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>

namespace av::net {

struct NetError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

struct Url {
    bool tls = false;
    std::string host;  // without brackets
    int port = 80;
    std::string base_path;  // no trailing slash
};

// Accepts http://host[:port][/path] and https://...; anything else (user info, query, other schemes) throws.
Url parse_url(const std::string &url);

// Whether a token may go to this URL: https, or a loopback host (localhost, 127.0.0.0/8, ::1).
bool may_send_credentials(const Url &url);

struct Response {
    int status = 0;
    std::map<std::string, std::string> headers;  // lower-case names
    std::string body;                            // empty when a sink consumed it
};

using Sink = std::function<void(const char *, std::size_t)>;
using Headers = std::map<std::string, std::string>;

constexpr std::size_t kMaxBody = 512u * 1024 * 1024;  // a buffered (JSON) response may not be larger

// One keep-alive connection to one server. Not thread-safe: use one per thread.
class Client {
public:
    Client(const Url &url, Headers headers, int timeout_seconds);
    ~Client();
    Client(const Client &) = delete;
    Client &operator=(const Client &) = delete;

    // With a sink the body of a 2xx answer is streamed into it instead of being buffered.
    Response request(const std::string &method, const std::string &path, const std::string &body = {},
                     const Headers &extra = {}, const Sink &sink = {});

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// HTTP/1.1 response parsing for the socket transports (and the fuzzer). `read` returns 0 at end of stream.
using Reader = std::function<std::size_t(char *, std::size_t)>;
// `keep_alive` is set to whether the connection can carry another request.
Response read_response(const Reader &read, std::string &buffer, const std::string &method, const Sink &sink,
                       bool &keep_alive);

// What secures https here: "WinHTTP", "Network.framework", the OpenSSL version, or "none".
std::string tls_backend();

}  // namespace av::net
