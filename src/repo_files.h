// The small file operations on `.av/` that the native code shares with Python: same bytes, same locks.
#pragma once

#include <chrono>
#include <cstdio>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <thread>

#include "py_json.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <sys/file.h>
#include <unistd.h>
#endif

namespace av::repo {

namespace fs = std::filesystem;

[[noreturn]] inline void fail(const std::string &why) { throw std::runtime_error(why); }

inline std::optional<std::string> read_file(const fs::path &path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return std::nullopt;
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

inline std::string strip(const std::string &text) {
    std::size_t from = text.find_first_not_of(" \t\r\n"), to = text.find_last_not_of(" \t\r\n");
    return from == std::string::npos ? std::string() : text.substr(from, to - from + 1);
}

inline std::string read_stripped(const fs::path &path) { return strip(read_file(path).value_or("")); }

inline std::string random_hex(int bytes) {
    std::random_device device;
    std::string out;
    char two[3];
    for (int i = 0; i < bytes; ++i) {
        std::snprintf(two, sizeof two, "%02x", (unsigned)(device() & 0xFF));
        out += two;
    }
    return out;
}

// Python's text mode writes "\n" as CRLF on Windows.
inline std::string platform_text(const std::string &text) {
#ifdef _WIN32
    std::string out;
    out.reserve(text.size());
    for (char c : text) {
        if (c == '\n') out += '\r';
        out += c;
    }
    return out;
#else
    return text;
#endif
}

// Writes `bytes` in one call chain and, on request, flushes them to the disk.
// `owner_only` creates the file unreadable for others (POSIX; on Windows the folder's ACL decides).
inline bool write_and_close(const fs::path &path, const std::string &bytes, bool append, bool durable,
                            bool owner_only = false) {
#ifdef _WIN32
    (void)owner_only;
    HANDLE file = CreateFileW(path.c_str(), append ? FILE_APPEND_DATA : GENERIC_WRITE, FILE_SHARE_READ, nullptr,
                              append ? OPEN_ALWAYS : CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    DWORD written = 0;
    bool ok = WriteFile(file, bytes.data(), (DWORD)bytes.size(), &written, nullptr) && written == bytes.size() &&
              (!durable || FlushFileBuffers(file));
    CloseHandle(file);
    return ok;
#else
    int fd = ::open(path.c_str(), O_WRONLY | O_CREAT | (append ? O_APPEND : O_EXCL), owner_only ? 0600 : 0644);
    if (fd < 0) return false;
    std::size_t done = 0;
    while (done < bytes.size()) {
        ssize_t n = ::write(fd, bytes.data() + done, bytes.size() - done);
        if (n <= 0) break;
        done += (std::size_t)n;
    }
    bool ok = done == bytes.size() && (!durable || ::fsync(fd) == 0);
    ::close(fd);
    return ok;
#endif
}

inline void write_atomically(const fs::path &path, const std::string &bytes, bool durable, bool owner_only = false) {
    fs::create_directories(path.parent_path());
    fs::path temporary = path;
    temporary += ".tmp." + random_hex(4);
    bool ok = write_and_close(temporary, bytes, false, durable, owner_only);
#ifdef _WIN32
    for (int attempt = 0; ok && attempt < 40; ++attempt) {
        if (MoveFileExW(temporary.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING)) return;
        Sleep(50);  // another process is reading the target
    }
#else
    if (ok && std::rename(temporary.c_str(), path.c_str()) == 0) return;
#endif
    std::error_code ignored;
    fs::remove(temporary, ignored);
    fail("cannot write " + path.u8string());
}

// The same OS lock as fsutil.RepoLock (one byte at offset 0 on Windows, flock elsewhere).
class FileLock {
public:
    FileLock(const fs::path &path, int wait_ms) {
        auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(wait_ms);
#ifdef _WIN32
        handle_ = CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                              OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (handle_ == INVALID_HANDLE_VALUE) fail("cannot open the lock file");
#else
        fd_ = ::open(path.c_str(), O_RDWR | O_CREAT, 0644);
        if (fd_ < 0) fail("cannot open the lock file");
#endif
        while (!try_lock()) {
            if (std::chrono::steady_clock::now() >= deadline) {
                close();
                fail("the repository is locked");
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }
    }
    ~FileLock() { close(); }
    FileLock(const FileLock &) = delete;
    FileLock &operator=(const FileLock &) = delete;

private:
    bool try_lock() {
#ifdef _WIN32
        OVERLAPPED at{};
        return LockFileEx(handle_, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &at) != 0;
#else
        return ::flock(fd_, LOCK_EX | LOCK_NB) == 0;
#endif
    }
    void close() {
#ifdef _WIN32
        if (handle_ != INVALID_HANDLE_VALUE) CloseHandle(handle_);  // releases the lock
        handle_ = INVALID_HANDLE_VALUE;
#else
        if (fd_ >= 0) ::close(fd_);
        fd_ = -1;
#endif
    }
#ifdef _WIN32
    HANDLE handle_ = INVALID_HANDLE_VALUE;
#else
    int fd_ = -1;
#endif
};

inline std::string now_iso() {  // refs._now()
    std::time_t now = std::time(nullptr);
    std::tm utc{};
#ifdef _WIN32
    gmtime_s(&utc, &now);
#else
    gmtime_r(&now, &utc);
#endif
    char text[40];
    std::strftime(text, sizeof text, "%Y-%m-%dT%H:%M:%S+00:00", &utc);
    return text;
}

inline void append_reflog(const fs::path &root, const std::string &ref, const std::string &old, const std::string &next,
                          const std::string &action) {
    fs::path path = root / ".av" / "logs" / fs::u8path(ref);
    fs::create_directories(path.parent_path());
    pyjson::Json entry = {{"old", old}, {"new", next}, {"action", action}, {"time", now_iso()}};
    if (!write_and_close(path, pyjson::dump(entry, pyjson::Style::Compact) + "\n", true, false))
        fail("cannot write the reflog");
}

// refs.write_ref: point the ref, then log the move on it and on HEAD when HEAD follows it.
inline void write_ref(const fs::path &root, const std::string &ref, const std::string &next, const std::string &action,
                      bool durable) {
    fs::path path = root / ".av" / fs::u8path(ref);
    std::string old = read_stripped(path);
    write_atomically(path, next, durable);
    if (old == next) return;
    append_reflog(root, ref, old, next, action);
    if (read_stripped(root / ".av" / "HEAD") == "ref: " + ref) append_reflog(root, "HEAD", old, next, action);
}

}  // namespace av::repo
