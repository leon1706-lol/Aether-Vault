// The C ABI of av_driver.h: the runtime's signed, length-prefixed JSON protocol over loopback TCP (core/ipc.py).
// Uses the repository's own SHA-256 (src/sha256.cpp) and the vendored JSON library (src/json.hpp).
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <new>
#include <utility>
#include <random>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
using socket_t = SOCKET;
static const socket_t NO_SOCKET = INVALID_SOCKET;
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
using socket_t = int;
static const socket_t NO_SOCKET = -1;
#endif

#include "av_driver.h"
#include "json.hpp"
#include "sha256.h"

using nlohmann::json;
namespace fs = std::filesystem;

struct av_driver {
    socket_t sock = NO_SOCKET;
    std::string secret;  // raw bytes
    long long counter = 0;
    std::string error;
};

namespace {

constexpr size_t MAX_FRAME = 8u * 1024u * 1024u;
thread_local std::string open_error;

struct Failure {
    int code;
    std::string message;
};

std::string environment(const char *name) {
#ifdef _WIN32
    const std::wstring wide(name, name + std::strlen(name));
    const wchar_t *value = _wgetenv(wide.c_str());
    return value ? fs::path(value).u8string() : std::string();
#else
    const char *value = std::getenv(name);
    return value ? value : "";
#endif
}

fs::path home() {
#ifdef _WIN32
    return fs::u8path(environment("USERPROFILE"));
#else
    return fs::u8path(environment("HOME"));
#endif
}

// Where the runtime publishes its port and secret (ipc.run_dir).
fs::path run_dir() {
    const std::string own = environment("AV_DRIVER_HOME");
    if (!own.empty()) return fs::u8path(own) / "run";
    const std::string xdg = environment("XDG_RUNTIME_DIR");
    if (!xdg.empty()) return fs::u8path(xdg) / "aether-vault" / "driver";
    return home() / ".aether-vault" / "run" / "driver";
}

std::string read_file(const fs::path &path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw Failure{AV_DRIVER_ERR_REQUIRED, "the AV Driver runtime is not running"};
    std::ostringstream out;
    out << in.rdbuf();
    return out.str();
}

std::string unhex(const std::string &text) {
    std::string out;
    auto value = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        return -1;
    };
    for (size_t i = 0; i + 1 < text.size(); i += 2) {
        const int high = value(text[i]), low = value(text[i + 1]);
        if (high < 0 || low < 0) break;
        out.push_back(static_cast<char>(high * 16 + low));
    }
    return out;
}

std::string digest(const std::string &data) {
    SHA256 hash;
    hash.update(data);
    const uint8_t *bytes = hash.digest();
    return std::string(reinterpret_cast<const char *>(bytes), 32);  // the hash object owns those bytes
}

std::string hmac_hex(const std::string &key, const std::string &message) {
    std::string block = key.size() > 64 ? digest(key) : key;
    block.resize(64, '\0');
    std::string inner(64, '\0'), outer(64, '\0');
    for (int i = 0; i < 64; ++i) {
        inner[i] = static_cast<char>(block[i] ^ 0x36);
        outer[i] = static_cast<char>(block[i] ^ 0x5c);
    }
    const std::string mac = digest(outer + digest(inner + message));
    static const char *digits = "0123456789abcdef";
    std::string out;
    for (unsigned char c : mac) {
        out.push_back(digits[c >> 4]);
        out.push_back(digits[c & 15]);
    }
    return out;
}

// The same text as Python's json.dumps(value, sort_keys=True, separators=(",", ":")) for strings, booleans and integers.
std::string canonical(const json &value) { return value.dump(-1, ' ', true); }

void send_all(socket_t sock, const std::string &data) {
    size_t sent = 0;
    while (sent < data.size()) {
#ifdef _WIN32
        const int count = send(sock, data.data() + sent, static_cast<int>(data.size() - sent), 0);
#else
        const ssize_t count = send(sock, data.data() + sent, data.size() - sent, MSG_NOSIGNAL);
#endif
        if (count <= 0) throw Failure{AV_DRIVER_ERR_REQUIRED, "the AV Driver runtime did not answer"};
        sent += static_cast<size_t>(count);
    }
}

std::string receive(socket_t sock, size_t length) {
    std::string out(length, '\0');
    size_t got = 0;
    while (got < length) {
#ifdef _WIN32
        const int count = recv(sock, &out[got], static_cast<int>(length - got), 0);
#else
        const ssize_t count = recv(sock, &out[got], length - got, 0);
#endif
        if (count <= 0) throw Failure{AV_DRIVER_ERR_REQUIRED, "the AV Driver runtime did not answer"};
        got += static_cast<size_t>(count);
    }
    return out;
}

int exit_code(const std::string &code) {
    static const std::pair<const char *, int> CODES[] = {
        {"auth_failed", AV_DRIVER_ERR_AUTH},          {"merge_conflict", AV_DRIVER_ERR_BRANCH_MOVED},
        {"format_unsupported", AV_DRIVER_ERR_FORMAT}, {"integrity_failed", AV_DRIVER_ERR_INTEGRITY},
        {"driver_required", AV_DRIVER_ERR_REQUIRED},  {"mount_failed", AV_DRIVER_ERR_MOUNT},
    };
    for (const auto &entry : CODES)
        if (code == entry.first) return entry.second;
    return AV_DRIVER_ERR_VALIDATION;
}

json call(av_driver &driver, const std::string &method, const json &asked) {
    json params = asked;
    if (const std::string token = environment("AV_AGENT_TOKEN"); !token.empty()) {
        params["_agent"] = token;  // an agent: the runtime applies the access rules
    }
    std::random_device random;
    const long long nonce = static_cast<long long>(((static_cast<uint64_t>(random()) << 32) ^ random()) >> 2);
    const long long ts = static_cast<long long>(std::time(nullptr));
    const long long id = ++driver.counter;
    const std::string signed_text =
        method + "\n" + canonical(params) + "\n" + std::to_string(nonce) + "\n" + std::to_string(ts);
    const json request = {{"v", 1},         {"id", id},   {"method", method}, {"params", params},
                          {"nonce", nonce}, {"ts", ts},   {"raw", true},      {"mac", hmac_hex(driver.secret, signed_text)}};
    const std::string body = canonical(request);
    if (body.size() > MAX_FRAME) throw Failure{AV_DRIVER_ERR_VALIDATION, "the request is too large"};
    const uint32_t length = htonl(static_cast<uint32_t>(body.size()));
    send_all(driver.sock, std::string(reinterpret_cast<const char *>(&length), 4) + body);

    uint32_t announced = 0;
    std::memcpy(&announced, receive(driver.sock, 4).data(), 4);
    announced = ntohl(announced);
    if (announced > MAX_FRAME) throw Failure{AV_DRIVER_ERR_VALIDATION, "the answer is too large"};
    const json answer = json::parse(receive(driver.sock, announced));
    const bool ok = answer.at("ok").get<bool>();
    const std::string text = answer.at("text").get<std::string>();
    const std::string expected = hmac_hex(driver.secret, std::to_string(id) + "\n" + (ok ? "1" : "0") + "\n" + text);
    const std::string given = answer.at("mac").get<std::string>();
    unsigned difference = given.size() == expected.size() ? 0u : 1u;
    for (size_t i = 0; i < expected.size() && i < given.size(); ++i)
        difference |= static_cast<unsigned>(expected[i] ^ given[i]);
    if (answer.at("id").get<long long>() != id || difference)
        throw Failure{AV_DRIVER_ERR_AUTH, "the answer was not signed by the AV Driver runtime"};
    json payload = json::parse(text);
    if (!ok) throw Failure{exit_code(payload.value("code", "")), payload.value("message", "the runtime refused the request")};
    return payload;
}

void drop(socket_t sock) {
    if (sock == NO_SOCKET) return;
#ifdef _WIN32
    closesocket(sock);
#else
    close(sock);
#endif
}

template <typename Work>
int guarded(std::string &error, Work work) {
    try {
        work();
        error.clear();
        return AV_DRIVER_OK;
    } catch (const Failure &failure) {
        error = failure.message;
        return failure.code;
    } catch (const fs::filesystem_error &) {
        error = "a path is not valid UTF-8 or cannot be used";
        return AV_DRIVER_ERR_VALIDATION;
    } catch (const std::system_error &) {
        error = "a path is not valid UTF-8 or cannot be used";
        return AV_DRIVER_ERR_VALIDATION;
    } catch (const std::exception &other) {
        error = other.what();
        return AV_DRIVER_ERR_VALIDATION;
    }
}

std::string absolute(const char *path) { return fs::absolute(fs::u8path(path)).lexically_normal().u8string(); }

}  // namespace

extern "C" {

int av_driver_abi_version(void) { return AV_DRIVER_ABI_VERSION; }

int av_driver_open(av_driver **out) {
    if (!out) return AV_DRIVER_ERR_VALIDATION;
    *out = nullptr;
    av_driver *driver = new (std::nothrow) av_driver();
    if (!driver) return AV_DRIVER_ERR_VALIDATION;
    const int code = guarded(open_error, [&] {
#ifdef _WIN32
        WSADATA data;
        WSAStartup(MAKEWORD(2, 2), &data);
#endif
        const json endpoint = json::parse(read_file(run_dir() / "endpoint.json"));
        if (endpoint.value("protocol", 0) != 1)
            throw Failure{AV_DRIVER_ERR_FORMAT, "the runtime speaks another protocol than this library"};
        std::string secret = read_file(run_dir() / "secret");
        driver->secret = unhex(secret);
        driver->sock = socket(AF_INET, SOCK_STREAM, 0);
        sockaddr_in address{};
        address.sin_family = AF_INET;
        address.sin_port = htons(static_cast<uint16_t>(endpoint.at("port").get<int>()));
        address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        if (driver->sock == NO_SOCKET || connect(driver->sock, reinterpret_cast<sockaddr *>(&address), sizeof(address)) != 0)
            throw Failure{AV_DRIVER_ERR_REQUIRED, "the AV Driver runtime did not answer"};
#ifdef _WIN32
        const DWORD wait = 130000;
#else
        const timeval wait{130, 0};
#endif
        setsockopt(driver->sock, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char *>(&wait), sizeof(wait));
    });
    if (code != AV_DRIVER_OK) {
        drop(driver->sock);
        delete driver;
        return code;
    }
    *out = driver;
    return AV_DRIVER_OK;
}

void av_driver_close(av_driver *driver) {
    if (!driver) return;
    drop(driver->sock);
    delete driver;
}

int av_driver_mount(av_driver *driver, const char *repo, const char *ref, const char *path, const char *mode) {
    if (!driver) return AV_DRIVER_ERR_VALIDATION;
    return guarded(driver->error, [&] {
        if (!repo || !path) throw Failure{AV_DRIVER_ERR_VALIDATION, "a mount needs a repository and a path"};
        json params = {{"path", absolute(path)},
                       {"repo", {{"kind", "local"}, {"root", absolute(repo)}}},
                       {"ref", ref ? ref : "HEAD"},
                       {"mode", mode ? mode : "read-only"}};
        call(*driver, "mount", params);
    });
}

int av_driver_unmount(av_driver *driver, const char *target, int discard) {
    if (!driver) return AV_DRIVER_ERR_VALIDATION;
    return guarded(driver->error, [&] {
        if (!target) throw Failure{AV_DRIVER_ERR_VALIDATION, "name the mount to take down"};
        call(*driver, "unmount", {{"target", target}, {"discard", discard != 0}});
    });
}

int av_driver_status(av_driver *driver, char *out, size_t capacity, size_t *needed) {
    if (!driver) return AV_DRIVER_ERR_VALIDATION;
    return guarded(driver->error, [&] {
        const std::string text = canonical(call(*driver, "mounts", json::object()));
        if (needed) *needed = text.size() + 1;
        if (!out || capacity < text.size() + 1) throw Failure{AV_DRIVER_ERR_VALIDATION, "the buffer is too small"};
        std::memcpy(out, text.c_str(), text.size() + 1);
    });
}

const char *av_driver_last_error(const av_driver *driver) {
    return driver ? driver->error.c_str() : open_error.c_str();
}

}  // extern "C"
