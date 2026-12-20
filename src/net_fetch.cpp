#include "net_fetch.h"

#include <algorithm>
#include <atomic>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <stdexcept>
#include <thread>

#include "materialize.h"
#include "sha256.h"

namespace av::net {

namespace fs = std::filesystem;

namespace {

constexpr std::size_t kBatch = 256, kFewest = 16;
constexpr std::uint64_t kLargestFrame = 4u << 20;

fs::path object_file(const std::string &objects_dir, const std::string &hash) {
    return fs::u8path(objects_dir) / hash.substr(0, 2) / hash.substr(2);
}

// A received repository may hold a `.part` that links elsewhere; writing to it would write there.
void unlink_if_link(const fs::path &part) {
    std::error_code ignored;
    if (fs::is_symlink(fs::symlink_status(part, ignored))) fs::remove(part, ignored);
}

// The stream of POST /api/sync/batch-download: 64 hex digits, the size as 8 bytes big-endian, the bytes. Each frame
// is verified before it is published; anything unexpected leaves the rest to the single downloads.
void download_batch(Client &client, const std::string &objects_dir, const std::set<std::string> &wanted,
                    const std::string &request) {
    std::string buffer;
    bool broken = false;
    auto publish = [&](const char *data, std::size_t n) {
        if (broken) return;
        buffer.append(data, n);
        std::size_t at = 0;
        while (buffer.size() - at >= 72) {
            std::uint64_t size = 0;
            for (int i = 0; i < 8; ++i) size = (size << 8) | (unsigned char)buffer[at + 64 + (std::size_t)i];
            std::string hash = buffer.substr(at, 64);
            if (size > kLargestFrame || !wanted.count(hash)) {
                broken = true;
                return;
            }
            if (buffer.size() - at - 72 < size) break;
            if (SHA256::hash_bytes((const uint8_t *)buffer.data() + at + 72, (std::size_t)size) == hash) {
                fs::path dest = object_file(objects_dir, hash), part = dest;
                part += ".part";
                fs::create_directories(dest.parent_path());
                unlink_if_link(part);
                std::ofstream out(part, std::ios::binary);
                out.write(buffer.data() + at + 72, (std::streamsize)size);
                out.close();
                if (out) fs::rename(part, dest);
            }
            at += 72 + (std::size_t)size;
        }
        buffer.erase(0, at);
    };
    client.request("POST", "/api/sync/batch-download", request, {{"Content-Type", "application/json"}}, publish);
}

}  // namespace

void download_objects(const Url &url, const Headers &headers, int timeout_seconds, const std::string &objects_dir,
                      const std::vector<std::string> &hashes, const std::set<std::string> &tiny) {
    for (const std::string &hash : hashes)
        if (!files::is_object_id(hash)) throw std::runtime_error("bad object id");
    std::vector<std::string> rest = hashes, batched;
    for (const std::string &hash : hashes)
        if (tiny.count(hash)) batched.push_back(hash);
    if (batched.size() >= kFewest) {
        Client client(url, headers, timeout_seconds);
        for (std::size_t from = 0; from < batched.size(); from += kBatch) {
            std::set<std::string> wanted;
            std::string request = "[";
            for (std::size_t i = from; i < std::min(from + kBatch, batched.size()); ++i) {
                wanted.insert(batched[i]);
                request += (request.size() > 1 ? ",\"" : "\"") + batched[i] + "\"";
            }
            download_batch(client, objects_dir, wanted, request + "]");
        }
        rest.clear();
        for (const std::string &hash : hashes)
            if (!fs::exists(object_file(objects_dir, hash))) rest.push_back(hash);
    }
    std::atomic<std::size_t> next{0};
    std::mutex mutex;
    std::string failure;
    auto work = [&]() {
        try {
            Client client(url, headers, timeout_seconds);
            for (std::size_t i; (i = next++) < rest.size();) {
                const std::string &hash = rest[i];
                fs::path dest = object_file(objects_dir, hash);
                fs::create_directories(dest.parent_path());
                fs::path part = dest;
                part += ".part";
                unlink_if_link(part);
                if (fs::exists(part)) throw std::runtime_error("an interrupted download is waiting to be resumed");
                SHA256 sha;
                std::ofstream out(part, std::ios::binary);
                Response response;
                try {
                    response =
                        client.request("GET", "/api/objects/" + hash, {}, {}, [&](const char *data, std::size_t n) {
                            sha.update((const uint8_t *)data, n);
                            out.write(data, (std::streamsize)n);
                        });
                } catch (...) {
                    out.close();
                    std::error_code ignored;
                    if (fs::file_size(part, ignored) == 0) fs::remove(part, ignored);  // bytes stay, to be resumed
                    throw;
                }
                out.close();
                if (response.status != 200 || !out || sha.hexdigest() != hash) {
                    fs::remove(part);
                    throw std::runtime_error("an object could not be downloaded or did not match its hash");
                }
                fs::rename(part, dest);
            }
        } catch (const std::exception &error) {
            std::lock_guard<std::mutex> guard(mutex);
            failure = error.what();
            next = rest.size();
        }
    };
    std::vector<std::thread> threads;
    for (std::size_t i = 1; i < std::min<std::size_t>(8, rest.size()); ++i) threads.emplace_back(work);
    if (!rest.empty()) work();
    for (std::thread &thread : threads) thread.join();
    if (!failure.empty()) throw std::runtime_error(failure);
}

}  // namespace av::net
