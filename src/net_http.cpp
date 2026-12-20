#include "net_http.h"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <cstring>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winhttp.h>
#else
#include <netdb.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <Network/Network.h>
#include <dispatch/dispatch.h>
#elif defined(AV_WITH_OPENSSL)
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>
#endif
#include <csignal>
#endif

namespace av::net {
namespace {

std::string lower(std::string text) {
    std::transform(text.begin(), text.end(), text.begin(), [](unsigned char c) { return (char)std::tolower(c); });
    return text;
}

std::string trim(const std::string &text) {
    std::size_t from = text.find_first_not_of(" \t"), to = text.find_last_not_of(" \t\r");
    return from == std::string::npos ? std::string() : text.substr(from, to - from + 1);
}

bool has_line_break(const std::string &text) { return text.find_first_of("\r\n") != std::string::npos; }

constexpr std::size_t kMaxHeaderBytes = 64 * 1024;

}  // namespace

Url parse_url(const std::string &url) {
    Url out;
    std::string rest;
    if (lower(url.substr(0, 7)) == "http://") {
        rest = url.substr(7);
    } else if (lower(url.substr(0, 8)) == "https://") {
        out.tls = true;
        out.port = 443;
        rest = url.substr(8);
    } else {
        throw NetError("not an http(s) URL");
    }
    for (unsigned char c : rest)
        if (c <= 0x20 || c >= 0x7F) throw NetError("unsupported character in URL");
    if (rest.find_first_of("?#@\\") != std::string::npos) throw NetError("unsupported URL form");
    std::size_t slash = rest.find('/');
    std::string authority = rest.substr(0, slash);
    out.base_path = slash == std::string::npos ? "" : rest.substr(slash);
    while (!out.base_path.empty() && out.base_path.back() == '/') out.base_path.pop_back();
    std::string port;
    if (!authority.empty() && authority[0] == '[') {
        std::size_t close = authority.find(']');
        if (close == std::string::npos) throw NetError("bad IPv6 host");
        out.host = authority.substr(1, close - 1);
        if (close + 1 < authority.size()) {
            if (authority[close + 1] != ':') throw NetError("bad IPv6 host");
            port = authority.substr(close + 2);
        }
    } else {
        std::size_t colon = authority.find(':');
        out.host = authority.substr(0, colon);
        if (colon != std::string::npos) port = authority.substr(colon + 1);
    }
    if (out.host.empty()) throw NetError("no host in URL");
    if (!port.empty()) {
        if (port.size() > 5 || port.find_first_not_of("0123456789") != std::string::npos) throw NetError("bad port");
        out.port = std::atoi(port.c_str());
        if (out.port < 1 || out.port > 65535) throw NetError("bad port");
    }
    return out;
}

bool may_send_credentials(const Url &url) {
    if (url.tls) return true;
    std::string host = lower(url.host);
    if (host == "localhost" || host == "::1") return true;
    // A literal 127.x.y.z address only: a name that merely starts with "127." is not loopback.
    if (host.rfind("127.", 0) != 0) return false;
    return std::count(host.begin(), host.end(), '.') == 3 && host.find_first_not_of("0123456789.") == std::string::npos;
}

Response read_response(const Reader &read, std::string &buffer, const std::string &method, const Sink &sink,
                       bool &keep_alive) {
    auto more = [&]() -> bool {
        char chunk[64 * 1024];
        std::size_t n = read(chunk, sizeof chunk);
        if (n == 0) return false;
        buffer.append(chunk, n);
        return true;
    };
    auto line = [&]() -> std::string {
        std::size_t end;
        while ((end = buffer.find("\r\n")) == std::string::npos) {
            if (buffer.size() > kMaxHeaderBytes || !more()) throw NetError("truncated response");
        }
        std::string out = buffer.substr(0, end);
        buffer.erase(0, end + 2);
        return out;
    };  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here

    Response response;
    std::string status = line();
    if (status.rfind("HTTP/1.", 0) != 0 || status.size() < 12) throw NetError("not an HTTP/1 response");
    bool http11 = status[7] == '1';
    std::string code = status.substr(9, 3);
    if (code.find_first_not_of("0123456789") != std::string::npos) throw NetError("bad status line");
    response.status = std::atoi(code.c_str());
    if (response.status < 200) throw NetError("unexpected interim response");
    std::size_t header_bytes = 0;
    for (std::string header = line(); !header.empty(); header = line()) {
        header_bytes += header.size();
        std::size_t colon = header.find(':');
        if (colon == std::string::npos || header_bytes > kMaxHeaderBytes) throw NetError("bad header");
        std::string name = lower(header.substr(0, colon)), value = trim(header.substr(colon + 1));
        auto seen = response.headers.find(name);
        if (seen != response.headers.end() && name == "content-length" && seen->second != value)
            throw NetError("conflicting Content-Length");
        response.headers[name] = value;
    }
    std::string connection = lower(response.headers.count("connection") ? response.headers["connection"] : "");
    keep_alive = http11 ? connection != "close" : connection == "keep-alive";

    bool streaming = sink && response.status < 300;
    auto take = [&](std::size_t n) {
        if (streaming) {
            sink(buffer.data(), n);
        } else {
            if (response.body.size() + n > kMaxBody) throw NetError("response too large");
            response.body.append(buffer, 0, n);
        }
        buffer.erase(0, n);
    };
    auto exactly = [&](unsigned long long left) {
        while (left) {
            if (buffer.empty() && !more()) throw NetError("truncated body");
            std::size_t n = (std::size_t)std::min<unsigned long long>(left, buffer.size());
            take(n);
            left -= n;
        }
    };

    if (method == "HEAD" || response.status == 204 || response.status == 304) return response;
    if (response.headers.count("transfer-encoding")) {
        if (lower(response.headers["transfer-encoding"]) != "chunked") throw NetError("unsupported transfer encoding");
        for (;;) {
            std::string size = line();
            size = trim(size.substr(0, size.find(';')));
            if (size.empty() || size.size() > 8 || size.find_first_not_of("0123456789abcdefABCDEF") != std::string::npos)
                throw NetError("bad chunk size");
            unsigned long long n = std::strtoull(size.c_str(), nullptr, 16);
            if (n == 0) break;
            exactly(n);
            if (!line().empty()) throw NetError("bad chunk end");
        }
        for (std::string trailer = line(); !trailer.empty(); trailer = line()) {
        }
    } else if (response.headers.count("content-length")) {
        const std::string &length = response.headers["content-length"];
        if (length.empty() || length.size() > 15 || length.find_first_not_of("0123456789") != std::string::npos)
            throw NetError("bad Content-Length");
        exactly(std::strtoull(length.c_str(), nullptr, 10));
    } else {
        // Ends with the connection: a truncated body would look complete, so it is refused.
        throw NetError("response without a length");
    }
    return response;
}

#ifdef _WIN32

namespace {
std::wstring widen(const std::string &s) {
    if (s.empty()) return {};
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), (int)s.size(), nullptr, 0);
    if (n <= 0) throw NetError("invalid text");
    std::wstring w((std::size_t)n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &w[0], n);
    return w;
}

std::string narrow(const std::wstring &w) {
    if (w.empty()) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    std::string s((std::size_t)n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), &s[0], n, nullptr, nullptr);
    return s;
}

struct Handle {
    HINTERNET h = nullptr;
    ~Handle() {
        if (h) WinHttpCloseHandle(h);
    }
};
}  // namespace

struct Client::Impl {
    Url url;
    Headers headers;
    Handle session, connection;
};

Client::Client(const Url &url, Headers headers, int timeout_seconds) : impl_(new Impl) {
    impl_->url = url;
    impl_->headers = std::move(headers);
    impl_->session.h = WinHttpOpen(L"av-launcher", WINHTTP_ACCESS_TYPE_NO_PROXY, WINHTTP_NO_PROXY_NAME,
                                   WINHTTP_NO_PROXY_BYPASS, 0);
    if (!impl_->session.h) throw NetError("WinHttpOpen failed");
    int ms = timeout_seconds * 1000;
    WinHttpSetTimeouts(impl_->session.h, ms, ms, ms, ms);
    if (url.tls) {
        DWORD protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 | 0x00002000 /* TLS 1.3 */;
        if (!WinHttpSetOption(impl_->session.h, WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof protocols)) {
            protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2;
            if (!WinHttpSetOption(impl_->session.h, WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof protocols))
                throw NetError("TLS 1.2 is unavailable");
        }
    }
    impl_->connection.h = WinHttpConnect(impl_->session.h, widen(url.host).c_str(), (INTERNET_PORT)url.port, 0);
    if (!impl_->connection.h) throw NetError("WinHttpConnect failed");
}

Client::~Client() = default;

Response Client::request(const std::string &method, const std::string &path, const std::string &body,
                         const Headers &extra, const Sink &sink) {
    Handle request;
    request.h = WinHttpOpenRequest(impl_->connection.h, widen(method).c_str(),
                                   widen(impl_->url.base_path + path).c_str(), nullptr, WINHTTP_NO_REFERER,
                                   WINHTTP_DEFAULT_ACCEPT_TYPES, impl_->url.tls ? WINHTTP_FLAG_SECURE : 0);
    if (!request.h) throw NetError("WinHttpOpenRequest failed");
    DWORD never = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
    WinHttpSetOption(request.h, WINHTTP_OPTION_REDIRECT_POLICY, &never, sizeof never);
    DWORD no_cookies = WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_AUTHENTICATION;
    WinHttpSetOption(request.h, WINHTTP_OPTION_DISABLE_FEATURE, &no_cookies, sizeof no_cookies);
    std::string head;
    Headers all = impl_->headers;
    for (const auto &h : extra) all[h.first] = h.second;
    for (const auto &h : all) {
        if (has_line_break(h.first) || has_line_break(h.second)) throw NetError("bad header value");
        head += h.first + ": " + h.second + "\r\n";
    }
    std::wstring whead = widen(head);
    if (!WinHttpSendRequest(request.h, whead.empty() ? WINHTTP_NO_ADDITIONAL_HEADERS : whead.c_str(),
                            whead.empty() ? 0 : (DWORD)-1L,
                            body.empty() ? WINHTTP_NO_REQUEST_DATA : (LPVOID)body.data(), (DWORD)body.size(),
                            (DWORD)body.size(), 0) ||
        !WinHttpReceiveResponse(request.h, nullptr))
        throw NetError("request failed (" + std::to_string(GetLastError()) + ")");

    Response response;
    DWORD status = 0, size = sizeof status;
    if (!WinHttpQueryHeaders(request.h, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             WINHTTP_HEADER_NAME_BY_INDEX, &status, &size, WINHTTP_NO_HEADER_INDEX))
        throw NetError("no status");
    response.status = (int)status;
    DWORD raw_size = 0;
    WinHttpQueryHeaders(request.h, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX,
                        WINHTTP_NO_OUTPUT_BUFFER, &raw_size, WINHTTP_NO_HEADER_INDEX);
    if (raw_size > 2 * kMaxHeaderBytes) throw NetError("headers too large");
    std::wstring raw(raw_size / sizeof(wchar_t), L'\0');
    if (raw_size && WinHttpQueryHeaders(request.h, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX,
                                        &raw[0], &raw_size, WINHTTP_NO_HEADER_INDEX)) {
        std::string text = narrow(raw.substr(0, raw_size / sizeof(wchar_t)));
        for (std::size_t from = text.find("\r\n"); from != std::string::npos;) {
            from += 2;
            std::size_t end = text.find("\r\n", from);
            std::string header = text.substr(from, end == std::string::npos ? std::string::npos : end - from);
            std::size_t colon = header.find(':');
            if (colon != std::string::npos)
                response.headers[lower(header.substr(0, colon))] = trim(header.substr(colon + 1));
            from = end;
        }
    }

    bool streaming = sink && response.status < 300;
    unsigned long long received = 0;
    std::string chunk(256 * 1024, '\0');
    for (;;) {
        DWORD got = 0;
        if (!WinHttpReadData(request.h, &chunk[0], (DWORD)chunk.size(), &got)) throw NetError("read failed");
        if (!got) break;
        received += got;
        if (streaming) {
            sink(chunk.data(), got);
        } else {
            if (response.body.size() + got > kMaxBody) throw NetError("response too large");
            response.body.append(chunk.data(), got);
        }
    }
    auto length = response.headers.find("content-length");
    if (method != "HEAD" && length != response.headers.end() &&
        std::strtoull(length->second.c_str(), nullptr, 10) != received)
        throw NetError("truncated body");
    return response;
}

#else  // POSIX

namespace {

struct Transport {
    virtual ~Transport() = default;
    virtual void write_all(const char *data, std::size_t length) = 0;
    virtual std::size_t read_some(char *out, std::size_t length) = 0;  // 0 at end of stream
};

struct Socket : Transport {
    int fd = -1;
    Socket(const Url &url, int timeout_seconds) {
        std::signal(SIGPIPE, SIG_IGN);
        addrinfo hints{}, *found = nullptr;
        hints.ai_family = AF_UNSPEC;
        hints.ai_socktype = SOCK_STREAM;
        if (getaddrinfo(url.host.c_str(), std::to_string(url.port).c_str(), &hints, &found) != 0)
            throw NetError("cannot resolve " + url.host);
        timeval timeout{};
        timeout.tv_sec = timeout_seconds;
        for (addrinfo *a = found; a && fd < 0; a = a->ai_next) {
            int s = ::socket(a->ai_family, a->ai_socktype, a->ai_protocol);
            if (s < 0) continue;
            setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
            setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
            if (::connect(s, a->ai_addr, a->ai_addrlen) == 0)
                fd = s;
            else
                ::close(s);
        }
        freeaddrinfo(found);
        if (fd < 0) throw NetError("cannot connect to " + url.host);
    }
    ~Socket() override {
        if (fd >= 0) ::close(fd);
    }
    void write_all(const char *data, std::size_t length) override {
        while (length) {
            ssize_t n = ::write(fd, data, length);
            if (n <= 0) throw NetError("write failed");
            data += n;
            length -= (std::size_t)n;
        }
    }
    std::size_t read_some(char *out, std::size_t length) override {
        ssize_t n = ::read(fd, out, length);
        if (n < 0) throw NetError("read failed or timed out");
        return (std::size_t)n;
    }
};

#ifdef __APPLE__

// Network.framework with its default trust evaluation and host name check.
struct Secure : Transport {
    nw_connection_t connection = nullptr;
    dispatch_queue_t queue = nullptr;
    dispatch_semaphore_t signal = nullptr;
    int timeout;

    bool wait() {
        return dispatch_semaphore_wait(signal, dispatch_time(DISPATCH_TIME_NOW, (int64_t)timeout * NSEC_PER_SEC)) == 0;
    }

    Secure(const Url &url, int timeout_seconds) : timeout(timeout_seconds) {
        nw_endpoint_t endpoint = nw_endpoint_create_host(url.host.c_str(), std::to_string(url.port).c_str());
        nw_parameters_t parameters = nw_parameters_create_secure_tcp(
            ^(nw_protocol_options_t options) {
              sec_protocol_options_t sec = nw_tls_copy_sec_protocol_options(options);
              sec_protocol_options_set_min_tls_protocol_version(sec, tls_protocol_version_TLSv12);
              nw_release(sec);
            },
            NW_PARAMETERS_DEFAULT_CONFIGURATION);
        nw_parameters_set_prefer_no_proxy(parameters, true);
        connection = nw_connection_create(endpoint, parameters);
        nw_release(endpoint);
        nw_release(parameters);
        queue = dispatch_queue_create("av.net", DISPATCH_QUEUE_SERIAL);
        signal = dispatch_semaphore_create(0);
        __block int state = 0;
        dispatch_semaphore_t ready = signal;
        nw_connection_set_queue(connection, queue);
        nw_connection_set_state_changed_handler(connection, ^(nw_connection_state_t next, nw_error_t error) {
          (void)error;
          if (state) return;
          if (next == nw_connection_state_ready)
              state = 1;
          else if (next == nw_connection_state_failed || next == nw_connection_state_waiting)
              state = -1;
          else
              return;
          dispatch_semaphore_signal(ready);
        });
        nw_connection_start(connection);
        if (!wait() || state != 1) {
            close_connection();
            throw NetError("TLS connection failed");
        }
    }
    void close_connection() {
        if (!connection) return;
        nw_connection_set_state_changed_handler(connection, nullptr);
        nw_connection_cancel(connection);
        nw_release(connection);
        connection = nullptr;
    }
    ~Secure() override { close_connection(); }

    void write_all(const char *data, std::size_t length) override {
        dispatch_data_t payload = dispatch_data_create(data, length, queue, DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        __block bool failed = false;
        dispatch_semaphore_t done = signal;
        nw_connection_send(connection, payload, NW_CONNECTION_DEFAULT_MESSAGE_CONTEXT, false, ^(nw_error_t error) {
          failed = error != nullptr;
          dispatch_semaphore_signal(done);
        });
        dispatch_release(payload);
        if (!wait() || failed) throw NetError("write failed");
    }
    std::size_t read_some(char *out, std::size_t length) override {
        __block std::size_t got = 0;
        __block bool failed = false;
        dispatch_semaphore_t done = signal;
        nw_connection_receive(connection, 1, (uint32_t)length,
                              ^(dispatch_data_t content, nw_content_context_t context, bool complete, nw_error_t error) {
                                (void)context;
                                (void)complete;
                                if (content) {
                                    dispatch_data_apply(content, ^bool(dispatch_data_t region, size_t offset,
                                                                       const void *bytes, size_t size) {
                                      (void)region;
                                      std::memcpy(out + offset, bytes, size);
                                      got += size;
                                      return true;
                                    });
                                }
                                failed = error != nullptr && !content;
                                dispatch_semaphore_signal(done);
                              });
        if (!wait() || failed) throw NetError("read failed or timed out");
        return got;
    }
};

#elif defined(AV_WITH_OPENSSL)

// OpenSSL over our socket: system trust store (or SSL_CERT_FILE), host name check, TLS 1.2 or newer.
struct Secure : Transport {
    Socket socket;
    SSL_CTX *context = nullptr;
    SSL *ssl = nullptr;

    void free_all() {
        if (ssl) SSL_free(ssl);
        if (context) SSL_CTX_free(context);
        ssl = nullptr;
        context = nullptr;
    }

    Secure(const Url &url, int timeout_seconds) : socket(url, timeout_seconds) {
        context = SSL_CTX_new(TLS_client_method());
        const char *bundle = std::getenv("REQUESTS_CA_BUNDLE");
        bool trusted = context && SSL_CTX_set_min_proto_version(context, TLS1_2_VERSION) == 1 &&
                       (bundle && *bundle ? SSL_CTX_load_verify_locations(context, bundle, nullptr) == 1
                                          : SSL_CTX_set_default_verify_paths(context) == 1);
        // A statically linked OpenSSL only knows its build-time directory; distributions keep the bundle elsewhere.
        const char *chosen = std::getenv("SSL_CERT_FILE");
        if (trusted && !(bundle && *bundle) && !(chosen && *chosen)) {
            for (const char *path : {"/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                                     "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem"})
                if (SSL_CTX_load_verify_locations(context, path, nullptr) == 1) break;
        }
        if (!trusted) {
            free_all();
            throw NetError("cannot set up TLS");
        }
        SSL_CTX_set_verify(context, SSL_VERIFY_PEER, nullptr);
        ssl = SSL_new(context);
        bool is_address = url.host.find_first_not_of("0123456789.") == std::string::npos ||
                          url.host.find(':') != std::string::npos;
        bool named = ssl && (is_address ? X509_VERIFY_PARAM_set1_ip_asc(SSL_get0_param(ssl), url.host.c_str()) == 1
                                        : SSL_set1_host(ssl, url.host.c_str()) == 1 &&
                                              SSL_set_tlsext_host_name(ssl, url.host.c_str()) == 1);
        if (!named || SSL_set_fd(ssl, socket.fd) != 1 || SSL_connect(ssl) != 1 ||
            SSL_get_verify_result(ssl) != X509_V_OK) {
            free_all();
            throw NetError("TLS handshake or certificate check failed");
        }
    }
    ~Secure() override { free_all(); }
    void write_all(const char *data, std::size_t length) override {
        while (length) {
            int n = SSL_write(ssl, data, (int)std::min<std::size_t>(length, 1 << 30));
            if (n <= 0) throw NetError("write failed");
            data += n;
            length -= (std::size_t)n;
        }
    }
    std::size_t read_some(char *out, std::size_t length) override {
        int n = SSL_read(ssl, out, (int)std::min<std::size_t>(length, 1 << 30));
        if (n > 0) return (std::size_t)n;
        if (SSL_get_error(ssl, n) == SSL_ERROR_ZERO_RETURN) return 0;
        throw NetError("read failed");
    }
};

#endif

std::unique_ptr<Transport> open_transport(const Url &url, int timeout_seconds) {
    if (!url.tls) return std::make_unique<Socket>(url, timeout_seconds);
#if defined(__APPLE__) || defined(AV_WITH_OPENSSL)
    return std::make_unique<Secure>(url, timeout_seconds);
#else
    throw NetError("this build has no TLS");
#endif
}

}  // namespace

struct Client::Impl {
    Url url;
    Headers headers;
    int timeout = 30;
    std::unique_ptr<Transport> transport;
    std::string buffer;
};

Client::Client(const Url &url, Headers headers, int timeout_seconds) : impl_(new Impl) {
    impl_->url = url;
    impl_->headers = std::move(headers);
    impl_->timeout = timeout_seconds;
}

Client::~Client() = default;

Response Client::request(const std::string &method, const std::string &path, const std::string &body,
                         const Headers &extra, const Sink &sink) {
    const Url &url = impl_->url;
    std::string host = url.host.find(':') != std::string::npos ? "[" + url.host + "]" : url.host;
    if (url.port != (url.tls ? 443 : 80)) host += ":" + std::to_string(url.port);
    std::string target = url.base_path + path;
    if (has_line_break(method) || target.find_first_of("\r\n ") != std::string::npos) throw NetError("bad request line");
    std::string request = method + " " + target + " HTTP/1.1\r\nHost: " + host + "\r\nUser-Agent: av-launcher\r\n";
    Headers all = impl_->headers;
    for (const auto &h : extra) all[h.first] = h.second;
    for (const auto &h : all) {
        if (has_line_break(h.first) || has_line_break(h.second)) throw NetError("bad header value");
        request += h.first + ": " + h.second + "\r\n";
    }
    if (!body.empty() || method == "POST" || method == "PUT")
        request += "Content-Length: " + std::to_string(body.size()) + "\r\n";
    request += "\r\n" + body;

    if (!impl_->transport) {
        impl_->buffer.clear();
        impl_->transport = open_transport(url, impl_->timeout);
    }
    try {
        impl_->transport->write_all(request.data(), request.size());
        Transport *transport = impl_->transport.get();
        bool keep_alive = false;
        Response response = read_response([transport](char *out, std::size_t n) { return transport->read_some(out, n); },
                                          impl_->buffer, method, sink, keep_alive);
        if (!keep_alive) impl_->transport.reset();
        return response;
    } catch (...) {
        impl_->transport.reset();
        throw;
    }
}

#endif

std::string tls_backend() {
#ifdef _WIN32
    return "WinHTTP";
#elif defined(__APPLE__)
    return "Network.framework";
#elif defined(AV_WITH_OPENSSL)
    return OpenSSL_version(OPENSSL_VERSION);
#else
    return "none";
#endif
}

}  // namespace av::net
