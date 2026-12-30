#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <algorithm>
#include <array>
#include <deque>
#include <set>
#include "sha256.h"
#include "thread_pool.h"
#include "hash_ahead.h"
#include "json.hpp"
#include "cdc.h"
#include "commit_writer.h"
#include "materialize.h"
#include "net_fetch.h"
#include "net_http.h"
#include "inflate.h"
#include "py_json.h"
#include "ungroup.h"

using json = nlohmann::json;

namespace py = pybind11;
namespace fs = std::filesystem;

namespace {
// V1.6.0 (Probleme.md): every path in this file arrives from Python as a UTF-8 `std::string`
// (pybind11's str<->std::string conversion is UTF-8, always). Passing that string directly
// to `fs::exists`/`fs::file_size`/`fs::last_write_time`/`std::ifstream`/`std::ofstream`
// implicitly constructs a `fs::path` via its `std::string` constructor, which on Windows
// interprets the bytes in the process's ANSI code page, not UTF-8 -- a non-ASCII filename
// (confirmed live: reproducibly threw "File not found" for a real, existing file with a
// Cyrillic name -- tests/test_core.py::test_hash_file_non_ascii_path) then either resolves
// to the wrong path or fails to resolve at all. `fs::u8path()` is the explicit, always-
// correct-regardless-of-platform way to build a `fs::path` from a UTF-8 byte string; every
// path-taking call in this file goes through it via this one helper.
inline fs::path to_path(const std::string& utf8) { return fs::u8path(utf8); }
}  // namespace

// ---------------------------------------------------------------------------
// V1.5.0: one shared, lazily-sized thread pool instead of a fresh ThreadPool spawned and
// joined on every single hash_file_tree/split_and_hash_safetensors/chunk_and_hash_file
// call -- previously each call paid full OS-thread-creation cost, and a Python-side pool of
// N workers each calling one of these would have spawned N pools of their own (~N^2
// threads). `set_max_threads()` is the C++ end of `AV_THREADS`/`--threads`
// (python/av_cli/core.py's resolve_threads()); 0 means "auto" (hardware_concurrency()).
// Contract: only ever call set_max_threads() from the CLI's single main thread before any
// hashing/chunking call, never concurrently with one -- true by construction, since av's
// own threading model always resolves the thread count once before staging begins.
// ---------------------------------------------------------------------------
namespace {
std::mutex g_pool_mutex;
std::unique_ptr<ThreadPool> g_pool;
size_t g_pool_size = 0;
size_t g_configured_threads = 0;  // 0 = auto

// V1.6.0: capped at 16 -- python/av_cli/core.py's configure_native_threads() docstring has
// always claimed this pool is "capped higher, at 16" than the Python-side pool (capped at
// 8), but nothing here actually enforced it; an uncapped hardware_concurrency() on a large
// box (a big CI runner, a many-core workstation) spawned one OS thread per core with no
// ceiling, each holding its own read buffer (see split_and_hash_safetensors_core /
// chunk_and_hash_file_core below). 16 matches what the daemon (opt-in, on by default since
// V1.6.0) needs to stay well inside a modest machine's memory budget while idle threads sit
// around between requests (release_pool() below is what actually frees them on idle).
constexpr size_t kMaxPoolThreads = 64;      // V1.8.0: ceiling for an explicit request (profile/env)
constexpr size_t kDefaultAutoThreads = 16;  // an unconfigured pool still sizes to min(cores, 16)

size_t resolve_thread_count(size_t requested) {
    if (requested > 0) return std::min(requested, kMaxPoolThreads);
    size_t n = g_configured_threads > 0 ? g_configured_threads
                                        : std::min<size_t>(std::thread::hardware_concurrency(), kDefaultAutoThreads);
    n = n > 0 ? n : 1;
    return std::min(n, kMaxPoolThreads);
}

ThreadPool& shared_pool(size_t requested_threads = 0) {
    size_t want = resolve_thread_count(requested_threads);
    std::lock_guard<std::mutex> lock(g_pool_mutex);
    if (!g_pool || g_pool_size != want) {
        g_pool = std::make_unique<ThreadPool>(want);
        g_pool_size = want;
    }
    return *g_pool;
}
}  // namespace

void set_max_threads(int n) {
    std::lock_guard<std::mutex> lock(g_pool_mutex);
    g_configured_threads = n > 0 ? std::min(static_cast<size_t>(n), kMaxPoolThreads) : 0;
    g_pool.reset();
    g_pool_size = 0;
}

int get_max_threads() {
    std::lock_guard<std::mutex> lock(g_pool_mutex);
    return static_cast<int>(g_configured_threads);
}

// V1.6.0: lets an idle daemon (opt-in, on by default) give back the OS threads and their
// read buffers a prior hashing call spun up, without ending the process. The pool is
// recreated lazily and transparently by the next call into shared_pool() -- callers never
// need to re-arm anything. Safe to call between requests only (the daemon holds its
// single-execution lock the whole time a request runs, so this can never race a live task);
// NOT safe to call while any hash_file_tree/split_and_hash_safetensors/chunk_and_hash_file
// call is in flight on another thread, same contract as set_max_threads().
void release_pool() {
    std::lock_guard<std::mutex> lock(g_pool_mutex);
    g_pool.reset();
    g_pool_size = 0;
}

std::string hash_backend() {
    return SHA256::backend_name();
}

bool set_hash_backend(const std::string& name) {
    return SHA256::set_backend(name.c_str());
}

std::string hash_file_sequential(const std::string& path) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    std::ifstream file(to_path(path), std::ios::binary);
    if (!file) throw std::runtime_error("Cannot open file: " + path);
    
    SHA256 sha;
    // V1.5.0: 8MB -> 1MB. The streaming digest is identical either way (SHA256::update is
    // called once per read regardless of buffer size); this only bounds per-in-flight-hash
    // memory under concurrency now that hash_file can run on N Python worker threads at
    // once (GIL released above) -- N * 8MB read buffers was real headroom on this project's
    // own 3.9GB dev box, N * 1MB is not.
    const size_t chunk_size = 1 * 1024 * 1024;
    std::vector<char> buffer(chunk_size);

    while (file.read(buffer.data(), buffer.size()) || file.gcount() > 0) {
        sha.update(reinterpret_cast<const uint8_t*>(buffer.data()), file.gcount());
    }
    return sha.hexdigest();
}

// WARNING: produces a *tree hash* (SHA-256 over concatenated per-chunk hashes), NOT the
// canonical file SHA-256 -- MUST NOT be used as the content-addressing object id, since
// the server verifies uploads against the plain whole-file hash. Kept for benchmarking only.
std::string hash_file_parallel(const std::string& path, size_t chunk_size = 8 * 1024 * 1024, int num_threads = 0) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    uintmax_t file_size = fs::file_size(to_path(path));

    // Only spin up a ThreadPool (thread creation + queue/condvar overhead) when there is
    // enough work to amortize it. For files that would yield only a couple of chunks the
    // sequential path is faster; require at least PARALLEL_MIN_CHUNKS chunks.
    const size_t PARALLEL_MIN_CHUNKS = 8;
    if (file_size < PARALLEL_MIN_CHUNKS * chunk_size) {
        return hash_file_sequential(path);
    }
    
    ThreadPool& pool = shared_pool(num_threads > 0 ? static_cast<size_t>(num_threads) : 0);

    size_t num_chunks = (file_size + chunk_size - 1) / chunk_size;
    auto cancel_flag = std::make_shared<std::atomic<bool>>(false);

    auto hash_chunk = [path, chunk_size, file_size, cancel_flag](size_t i) {
        if (cancel_flag->load()) return std::string("");
        std::ifstream file(to_path(path), std::ios::binary);
        if (!file) {
            // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
            cancel_flag->store(true);
            throw std::runtime_error("Cannot open file: " + path);
            // GCOVR_EXCL_STOP
        }

        size_t offset = i * chunk_size;
        size_t to_read = std::min(chunk_size, static_cast<size_t>(file_size - offset));

        file.seekg(offset);
        std::vector<char> buffer(to_read);
        if (!file.read(buffer.data(), to_read) || file.gcount() != to_read) {
            // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
            cancel_flag->store(true);
            throw std::runtime_error("Failed to read chunk at offset " + std::to_string(offset));
            // GCOVR_EXCL_STOP
        }

        SHA256 sha;
        sha.update(reinterpret_cast<const uint8_t*>(buffer.data()), to_read);
        return sha.hexdigest();
    };

    // Bounded in-flight window (V1.6.3): every queued task used to be enqueued up front,
    // so a 16-thread pool over an 8 MiB chunk size could hold 16 x 8 MiB of read buffers
    // (plus every task's future) at once. At most `window` chunk tasks are outstanding;
    // results are consumed oldest-first so the concatenation order -- and therefore the
    // hash -- is unchanged.
    const size_t window = std::min<size_t>(std::max<size_t>(pool.size(), 1), 4);
    std::deque<std::future<std::string>> in_flight;
    std::string concatenated_hashes;
    concatenated_hashes.reserve(num_chunks * 64);
    size_t next_chunk = 0;
    try {
        while (next_chunk < num_chunks || !in_flight.empty()) {
            while (next_chunk < num_chunks && in_flight.size() < window) {
                in_flight.push_back(pool.enqueue(hash_chunk, next_chunk));
                ++next_chunk;
            }
            concatenated_hashes += in_flight.front().get();
            in_flight.pop_front();
        }
    // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
    } catch (...) {
        cancel_flag->store(true);
        for (auto& fut : in_flight) {
            try { fut.wait(); } catch (...) {}
        }
        throw;
    }
    // GCOVR_EXCL_STOP

    SHA256 final_sha;
    final_sha.update(concatenated_hashes);
    return final_sha.hexdigest();
}

// The checksum list of a large object: the SHA-256 of every `block`-sized piece of [offset, offset + length), the last piece
// shorter. Read in parallel, at most a few blocks in flight; the list is in file order.
std::vector<std::string> hash_blocks(const std::string& path, uint64_t offset, uint64_t length, uint64_t block) {
    if (block == 0) throw std::invalid_argument("block size must be positive");
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    uintmax_t file_size = fs::file_size(to_path(path));
    if (offset > file_size || length > file_size - offset) throw std::runtime_error("Range is outside the file: " + path);
    const size_t count = static_cast<size_t>((length + block - 1) / block);
    std::vector<std::string> out;
    out.reserve(count);
    ThreadPool& pool = shared_pool(0);
    auto hash_one = [path, offset, length, block](size_t i) {
        const uint64_t start = static_cast<uint64_t>(i) * block;
        const size_t to_read = static_cast<size_t>(std::min<uint64_t>(block, length - start));
        std::ifstream file(to_path(path), std::ios::binary);
        std::vector<char> buffer(to_read);
        file.seekg(static_cast<std::streamoff>(offset + start));
        if (!file.read(buffer.data(), to_read) || static_cast<size_t>(file.gcount()) != to_read) {
            // GCOVR_EXCL_START I/O failure after a successful size check (file changed mid-call); not reproducible deterministically
            throw std::runtime_error("Failed to read block at offset " + std::to_string(offset + start));
            // GCOVR_EXCL_STOP
        }
        SHA256 sha;
        sha.update(reinterpret_cast<const uint8_t*>(buffer.data()), to_read);
        return sha.hexdigest();
    };
    const size_t window = std::min<size_t>(std::max<size_t>(pool.size(), 1), 8);
    std::deque<std::future<std::string>> in_flight;
    size_t next = 0;
    try {
        while (next < count || !in_flight.empty()) {
            while (next < count && in_flight.size() < window) {
                in_flight.push_back(pool.enqueue(hash_one, next));
                ++next;
            }
            out.push_back(in_flight.front().get());
            in_flight.pop_front();
        }
    // GCOVR_EXCL_START a failing block read after the size check; not reproducible deterministically
    } catch (...) {
        for (auto& fut : in_flight) {
            try { fut.wait(); } catch (...) {}
        }
        throw;
    }
    // GCOVR_EXCL_STOP
    return out;
}

std::string hash_bytes(const std::string& data) {
    return SHA256::hash_bytes(data);
}

constexpr size_t LIST_BLOCK = 1024 * 1024;  // the block of a checksum list, and the size every staging read has

// Buffers that block hashes on the pool may still be reading; a free one is used again.
class Buffers {
public:
    std::shared_ptr<std::vector<char>> next(const std::vector<char>* but = nullptr) {
        for (auto& kept : kept_)
            if (kept.use_count() == 1 && kept.get() != but) return kept;
        kept_.push_back(std::make_shared<std::vector<char>>(LIST_BLOCK));
        return kept_.back();
    }

private:
    std::vector<std::shared_ptr<std::vector<char>>> kept_;
};

// The checksum list of one object, hashed on the pool from the very buffers that are read for its other hashes, so that
// the file is read once. At most a few blocks are in flight.
class BlockList {
public:
    void add(std::shared_ptr<std::vector<char>> buffer, size_t size) {
        in_flight_.push_back(shared_pool(0).enqueue([buffer, size]() {
            SHA256 one;
            one.update(reinterpret_cast<const uint8_t*>(buffer->data()), size);
            return one.hexdigest();
        }));
        while (in_flight_.size() > 8) take();
    }
    std::vector<std::string> finish() {
        while (!in_flight_.empty()) take();
        return std::move(done_);
    }

private:
    void take() {
        done_.push_back(in_flight_.front().get());
        in_flight_.pop_front();
    }
    std::deque<std::future<std::string>> in_flight_;
    std::vector<std::string> done_;
};

// Reads src_path once, hashing it and writing dest_path; with `list`, the block hashes come from the same buffers.
std::string copy_hashing(const std::string& src_path, const std::string& dest_path, BlockList* list) {
    if (!fs::exists(to_path(src_path))) throw std::runtime_error("File not found: " + src_path);
    std::ifstream in(to_path(src_path), std::ios::binary);
    if (!in) throw std::runtime_error("Cannot open file: " + src_path);
    std::ofstream out(to_path(dest_path), std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("Cannot open destination for write: " + dest_path);

    SHA256 sha;
    Buffers buffers;
    const std::vector<char>* hashing = nullptr;
    av::HashAhead whole(sha, fs::file_size(to_path(src_path)) > 32 * LIST_BLOCK);  // hashed while the same block is written
    while (true) {
        const auto held = buffers.next(hashing);
        in.read(held->data(), static_cast<std::streamsize>(held->size()));
        const std::streamsize got = in.gcount();
        if (got <= 0) break;
        if (list) list->add(held, static_cast<size_t>(got));
        whole.feed(reinterpret_cast<const uint8_t*>(held->data()), static_cast<size_t>(got));
        hashing = held.get();
        out.write(held->data(), got);
        if (!out) throw std::runtime_error("Failed writing to " + dest_path);
    }
    whole.wait();
    out.close();
    return sha.hexdigest();
}

std::string hash_and_copy(const std::string& src_path, const std::string& dest_path) {
    return copy_hashing(src_path, dest_path, nullptr);
}

// hash_and_copy that also returns the checksum list of what it copied.
std::pair<std::string, std::vector<std::string>> hash_and_copy_blocks(const std::string& src_path, const std::string& dest_path) {
    BlockList list;
    std::string whole = copy_hashing(src_path, dest_path, &list);
    return {std::move(whole), list.finish()};
}

// TEST-ONLY (leading underscore, no docstring promise of stability): exercises
// SHA256::update() across an arbitrary sequence of call-size splits, which no real hashing
// path does -- hash_file_sequential always reads in fixed 8MB buffers, so the "top up a
// pending partial block left over from a previous update() call" branch of the V1.5.0
// bulk-update rewrite is otherwise never hit by real usage (8MB is itself a multiple of the
// 64-byte block size). Backs tests/test_core.py's randomized-chunk-split property test
// proving the rewrite is bit-for-bit identical to the original byte-at-a-time version.
std::string hash_bytes_split(const std::string& data, const std::vector<size_t>& splits) {
    SHA256 sha;
    size_t pos = 0;
    for (size_t n : splits) {
        if (pos >= data.size()) break;
        size_t take = std::min(n, data.size() - pos);
        sha.update(reinterpret_cast<const uint8_t*>(data.data()) + pos, take);
        pos += take;
    }
    if (pos < data.size()) {
        sha.update(reinterpret_cast<const uint8_t*>(data.data()) + pos, data.size() - pos);
    }
    return sha.hexdigest();
}

bool compare_metadata(const std::string& path, uint64_t expected_size, int64_t expected_mtime_ns) {
    if (!fs::exists(to_path(path))) return false;
    uintmax_t current_size = fs::file_size(to_path(path));
    if (current_size != expected_size) return false;
    
    auto ftime = fs::last_write_time(to_path(path));
    int64_t current_mtime = std::chrono::duration_cast<std::chrono::nanoseconds>(ftime.time_since_epoch()).count();
    
    return current_mtime == expected_mtime_ns;
}

py::dict get_file_metadata(const std::string& path) {
    py::dict result;
    if (!fs::exists(to_path(path))) {
        result["exists"] = false;
        result["size"] = 0;
        result["mtime_ns"] = 0;
        return result;
    }
    result["exists"] = true;
    result["size"] = static_cast<uint64_t>(fs::file_size(to_path(path)));
    auto ftime = fs::last_write_time(to_path(path));
    result["mtime_ns"] = static_cast<int64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(ftime.time_since_epoch()).count());
    return result;
// GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
}
// GCOVR_EXCL_STOP

struct LayerResult {
    std::string name;
    std::string hash;
    uint64_t size;
    uint64_t offset;
};

struct LayerSpec {
    std::string name;
    uint64_t abs_start;
    uint64_t size;
};

// Hashes each layer's byte range on the shared pool; results keep the order of `layers`.
std::vector<LayerResult> hash_layers(const std::string& path, const std::vector<LayerSpec>& layers);
std::vector<LayerSpec> gguf_layers(const std::string& path);

// Pure-C++ compute: no py:: types touched, safe to run under a released GIL. Split out of
// the pybind11-facing wrapper below specifically so that wrapper can release the GIL around
// this call -- adding py::call_guard directly to a py::list-returning def would be undefined
// behavior (it builds Python objects with the GIL already gone). See V1.5.0 CHANGELOG entry.
std::vector<LayerResult> split_and_hash_safetensors_core(const std::string& path) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    uint64_t total_size = static_cast<uint64_t>(fs::file_size(to_path(path)));
    if (total_size < 8) throw std::runtime_error("File too small to be a safetensors file: " + path);

    std::ifstream file(to_path(path), std::ios::binary);
    if (!file) throw std::runtime_error("Cannot open file: " + path);

    // The safetensors header length is an unvalidated, attacker-controllable 8-byte LE
    // integer. Without bounds checks a malformed/hostile file could make us allocate an
    // arbitrarily large buffer (OOM/DoS). Require the declared header to fit inside the file.
    uint64_t header_size = 0;
    file.read(reinterpret_cast<char*>(&header_size), 8);
    if (file.gcount() != 8) throw std::runtime_error("Failed to read header size");
    if (header_size > total_size - 8)
        throw std::runtime_error("Invalid safetensors header size (exceeds file): " + path);

    std::vector<char> header_buf(header_size);
    file.read(header_buf.data(), header_size);
    if (static_cast<uint64_t>(file.gcount()) != header_size)
        // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
        throw std::runtime_error("Failed to read JSON header");
        // GCOVR_EXCL_STOP

    // Parsed straight from the read buffer -- no intermediate std::string copy (V1.6.3).
    json header = json::parse(header_buf.begin(), header_buf.end());
    std::vector<char>().swap(header_buf);

    uint64_t base_offset = 8 + header_size;
    
    std::vector<LayerSpec> layers;
    // Layer 1: the 8-byte length prefix + JSON header itself
    layers.push_back({"__header__", 0, base_offset});

    for (auto& el : header.items()) {
        if (el.key() == "__metadata__") continue;
        auto& val = el.value();
        if (val.contains("data_offsets")) {
            auto offsets = val["data_offsets"];
            if (offsets.size() == 2) {
                uint64_t start = offsets[0].get<uint64_t>();
                uint64_t end = offsets[1].get<uint64_t>();
                // Guard against corrupt headers: reversed offsets (end < start) would
                // underflow `end - start` into a huge size, and out-of-range offsets would
                // read past EOF. Validate against the data section [base_offset, total_size).
                if (end < start)
                    throw std::runtime_error("Invalid data_offsets (end < start) for layer '" + el.key() + "' in " + path);
                if (base_offset + end > total_size)
                    throw std::runtime_error("Layer '" + el.key() + "' data_offsets exceed file size in " + path);
                layers.push_back({el.key(), base_offset + start, end - start});
            }
        }
    }

    std::sort(layers.begin(), layers.end(), [](const LayerSpec& a, const LayerSpec& b) {
        return a.abs_start < b.abs_start;
    });

    return hash_layers(path, layers);
}

std::vector<LayerResult> hash_layers(const std::string& path, const std::vector<LayerSpec>& layers) {
    ThreadPool& pool = shared_pool();
    std::vector<std::future<LayerResult>> futures;
    auto cancel_flag = std::make_shared<std::atomic<bool>>(false);

    for (const auto& layer : layers) {
        futures.push_back(pool.enqueue([path, layer, cancel_flag]() {
            if (cancel_flag->load()) return LayerResult{};
            std::ifstream f(to_path(path), std::ios::binary);
            if (!f) {
                // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                cancel_flag->store(true);
                throw std::runtime_error("Cannot open file: " + path);
                // GCOVR_EXCL_STOP
            }
            uint64_t absolute_offset = layer.abs_start;
            uint64_t size = layer.size;
            f.seekg(absolute_offset);
            
            SHA256 sha;
            // V1.6.0: 8MB -> 1MB, matching hash_file_sequential's own V1.5.0 reasoning --
            // each of up to kMaxPoolThreads layer-hashing tasks holds its own buffer
            // concurrently, so 8MB * 16 threads (128MB) was real headroom on this project's
            // own memory-constrained dev box that 1MB * 16 (16MB) is not; throughput is
            // unaffected since SHA-256 on a 1MB buffer is still far larger than any single
            // disk read's latency floor.
            const size_t chunk_size = 1 * 1024 * 1024;
            std::vector<char> buffer(chunk_size);
            uint64_t remaining = size;

            while (remaining > 0) {
                size_t to_read = std::min(static_cast<uint64_t>(chunk_size), remaining);
                f.read(buffer.data(), to_read);
                if (f.gcount() == 0) break;
                sha.update(reinterpret_cast<const uint8_t*>(buffer.data()), f.gcount());
                remaining -= f.gcount();
            }
            if (remaining > 0) {
                // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                cancel_flag->store(true);
                throw std::runtime_error("Truncated read for layer '" + layer.name + "' in " + path);
                // GCOVR_EXCL_STOP
            }

            LayerResult lr;
            lr.name = layer.name;
            lr.hash = sha.hexdigest();
            lr.size = size;
            lr.offset = absolute_offset;
            return lr;
        }));
    }

    std::vector<LayerResult> results;
    results.reserve(futures.size());
    for (auto& fut : futures) {
        try {
            results.push_back(fut.get());
        // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
        } catch (...) {
            cancel_flag->store(true);
            throw;
        }
        // GCOVR_EXCL_STOP
    }
    return results;
}

// pybind11-facing wrappers: the GIL is released only around the pure-C++ compute, then the result
// is built with it held again. `py::call_guard` cannot express that for a list-returning def.
py::list layer_list(const std::vector<LayerResult>& layer_results) {
    py::list results;
    for (auto& lr : layer_results) {
        py::dict d;
        d["name"] = lr.name;
        d["hash"] = lr.hash;
        d["size"] = lr.size;
        d["offset"] = lr.offset;
        results.append(d);
    }
    return results;
}

py::list split_and_hash_safetensors(const std::string& path) {
    std::vector<LayerResult> layer_results;
    {
        py::gil_scoped_release release;
        layer_results = split_and_hash_safetensors_core(path);
    }
    return layer_list(layer_results);
}

py::list split_and_hash_gguf(const std::string& path) {
    std::vector<LayerResult> layer_results;
    {
        py::gil_scoped_release release;
        layer_results = hash_layers(path, gguf_layers(path));
    }
    return layer_list(layer_results);
}

// ---------------------------------------------------------------------------
// Content-Defined Chunking (CDC) for opaque checkpoint formats (.pt/.pth/.ckpt)
// ---------------------------------------------------------------------------

struct ChunkResult {
    std::string hash;
    uint64_t size;
    uint64_t offset;
};

// Atomically publishes `len` bytes at `data` as the CAS object named `hash`
// (`objects_dir/<hash[:2]>/<hash[2:]>`), skipping the write entirely if that object already
// exists (the same "content-addressed, write-once" contract as Python's own
// `_atomic_publish_object`). Returns whether a NEW write happened (false = deduped).
bool publish_object_bytes(const fs::path& objects_dir, const std::string& hash,
                           const uint8_t* data, size_t len) {
    fs::path shard_dir = objects_dir / hash.substr(0, 2);
    fs::path dest = shard_dir / hash.substr(2);
    if (fs::exists(dest)) return false;
    fs::create_directories(shard_dir);
    fs::path tmp_path = shard_dir / (
        "rest.tmp." + std::to_string(
            std::chrono::steady_clock::now().time_since_epoch().count()));
    {
        std::ofstream out(tmp_path, std::ios::binary | std::ios::trunc);
        if (!out) throw std::runtime_error("Cannot open temp object for write: " + tmp_path.string());
        if (len > 0) out.write(reinterpret_cast<const char*>(data), static_cast<std::streamsize>(len));
        if (!out) {
            // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
            out.close();
            std::error_code rm_ec;
            fs::remove(tmp_path, rm_ec);
            throw std::runtime_error("Failed writing object " + hash);
            // GCOVR_EXCL_STOP
        }
    }
    std::error_code ec;
    fs::rename(tmp_path, dest, ec);
    if (ec) {
        // Another writer published the same content between our exists() check and this
        // rename (a real, benign race under concurrent staging) -- if the object is there
        // now, that IS the dedup outcome we wanted; only a genuine failure is an error.
        // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
        std::error_code rm_ec;
        fs::remove(tmp_path, rm_ec);
        if (!fs::exists(dest)) throw std::runtime_error("Failed to publish object " + hash + ": " + ec.message());
        return false;
        // GCOVR_EXCL_STOP
    }
    return true;
}

// Pure-C++ compute -- see split_and_hash_safetensors_core's comment for why this is split
// out from the pybind11-facing wrapper below (safe GIL release around a non-py::-returning
// function; unsafe to attempt directly on a py::list-returning def).
std::vector<ChunkResult> chunk_and_hash_file_core(const std::string& path,
                             uint64_t min_chunk = 512 * 1024,
                             uint64_t avg_chunk = 2ULL * 1024 * 1024,
                             uint64_t max_chunk = 8ULL * 1024 * 1024) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    if (min_chunk == 0 || avg_chunk < min_chunk || max_chunk < avg_chunk)
        throw std::runtime_error("Invalid chunk sizes: require min <= avg <= max, min > 0");
    uint64_t file_size = static_cast<uint64_t>(fs::file_size(to_path(path)));

    // Pass 1 (sequential, unavoidable — each boundary depends on all prior bytes): find
    // content-defined cut points with a gear rolling hash. One streaming read of the file.
    // Cut decision delegated to CdcCutter -- the SAME struct stage_cdc_core (below) uses,
    // so this and the fused path can never disagree about where a boundary falls.
    std::vector<uint64_t> offsets{0};
    {
        std::ifstream file(to_path(path), std::ios::binary);
        if (!file) throw std::runtime_error("Cannot open file: " + path);

        CdcCutter cutter(min_chunk, avg_chunk, max_chunk, file_size);
        std::vector<char> buffer(1024 * 1024);
        while (file) {
            file.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
            std::streamsize got = file.gcount();
            for (std::streamsize i = 0; i < got; ++i) {
                if (cutter.feed(static_cast<uint8_t>(buffer[static_cast<size_t>(i)]))) {
                    offsets.push_back(cutter.pos);
                }
            }
        }
    }

    // Pass 2 (parallel): SHA-256 each [offset[i], offset[i+1]) range independently.
    ThreadPool& pool = shared_pool();
    std::vector<std::future<ChunkResult>> futures;
    auto cancel_flag = std::make_shared<std::atomic<bool>>(false);

    for (size_t i = 0; i < offsets.size(); ++i) {
        uint64_t start = offsets[i];
        uint64_t end = (i + 1 < offsets.size()) ? offsets[i + 1] : file_size;
        futures.push_back(pool.enqueue([path, start, end, cancel_flag]() {
            if (cancel_flag->load()) return ChunkResult{};
            std::ifstream f(to_path(path), std::ios::binary);
            if (!f) {
                // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                cancel_flag->store(true);
                throw std::runtime_error("Cannot open file: " + path);
                // GCOVR_EXCL_STOP
            }
            f.seekg(static_cast<std::streamoff>(start));
            SHA256 sha;
            // V1.6.0: 8MB -> 1MB, same memory-bound reasoning as the safetensors layer
            // hasher above -- up to kMaxPoolThreads chunk-hashing tasks run concurrently.
            const size_t buf_size = 1 * 1024 * 1024;
            std::vector<char> buffer(buf_size);
            uint64_t remaining = end - start;
            while (remaining > 0) {
                uint64_t to_read = std::min<uint64_t>(buf_size, remaining);
                f.read(buffer.data(), static_cast<std::streamsize>(to_read));
                if (f.gcount() == 0) break;
                sha.update(reinterpret_cast<const uint8_t*>(buffer.data()),
                           static_cast<size_t>(f.gcount()));
                remaining -= static_cast<uint64_t>(f.gcount());
            }
            if (remaining > 0) {
                // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                cancel_flag->store(true);
                throw std::runtime_error("Truncated read in chunk at offset " + std::to_string(start));
                // GCOVR_EXCL_STOP
            }
            ChunkResult r;
            r.hash = sha.hexdigest();
            r.size = end - start;
            r.offset = start;
            return r;
        }));
    }

    std::vector<ChunkResult> results;
    results.reserve(futures.size());
    for (auto& fut : futures) {
        try {
            results.push_back(fut.get());
        // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
        } catch (...) {
            cancel_flag->store(true);
            throw;
        }
        // GCOVR_EXCL_STOP
    }
    return results;
}

// pybind11-facing wrapper -- see split_and_hash_safetensors's comment: GIL released only
// around the pure-C++ compute, py::list built afterward with the GIL held again.
py::list chunk_and_hash_file(const std::string& path,
                             uint64_t min_chunk = 512 * 1024,
                             uint64_t avg_chunk = 2ULL * 1024 * 1024,
                             uint64_t max_chunk = 8ULL * 1024 * 1024) {
    std::vector<ChunkResult> chunk_results;
    {
        py::gil_scoped_release release;
        chunk_results = chunk_and_hash_file_core(path, min_chunk, avg_chunk, max_chunk);
    }
    py::list results;
    for (auto& cr : chunk_results) {
        py::dict d;
        d["hash"] = cr.hash;
        d["size"] = cr.size;
        d["offset"] = cr.offset;
        results.append(d);
    }
    return results;
}


// V1.6.0 (WS4.1): fused single-read staging for CDC-chunked (opaque, non-safetensors)
// checkpoints. `chunk_and_hash_file_core` above still does TWO full read passes over the
// file (Pass 1 to find cut points, Pass 2 -- fully parallel, re-opening and re-reading the
// file per chunk -- to hash each range), and Python separately does a THIRD full read to
// slice+write each chunk's bytes into `.av/objects`. This does the cut-detection, the
// per-chunk (and whole-file) hashing, AND the CAS write in ONE single sequential pass:
// `CdcCutter::feed()` already inspects every byte one at a time (the rolling hash has an
// unavoidable sequential dependency), so accumulating that same byte into the current
// chunk's hash/buffer costs nothing extra beyond the buffer copy itself. SHA-256 updates
// are still batched in bulk per contiguous run between cut points (matching this project's
// own "never update() one byte at a time" rule), not fed byte-by-byte.
//
// Deliberately NOT threaded like chunk_and_hash_file_core's Pass 2 -- a fused single pass
// has no independent per-chunk ranges to parallelize over (each chunk's hash depends on
// having already read every byte up to its own cut, which the cutter itself must do
// sequentially anyway). The win here is fewer total bytes read off disk, not more CPU
// parallelism; see WS4.1's own scope note in this phase's CHANGELOG entry for the explicit
// decision to ship this piece now and leave the higher-risk safetensors overlap/streaming
// case on its existing (already fully parallel, already correct) legacy path.
struct StagedPart {
    std::string name;
    std::string hash;
    uint64_t size;
    uint64_t offset;
    bool written;  // false = deduped (an object with this hash already existed)
    std::vector<std::string> blocks{};  // the hashes of its 1 MiB blocks, when the caller asked for checksum lists
};

struct StageResult {
    std::string whole_hash;
    std::vector<StagedPart> parts;
    uint64_t bytes_written;
};

std::vector<StagedPart> stage_cdc_core_parts_only(const std::string& path,
                                                   const std::string& objects_dir_str,
                                                   uint64_t min_chunk, uint64_t avg_chunk,
                                                   uint64_t max_chunk,
                                                   std::string* out_whole_hash,
                                                   uint64_t* out_bytes_written) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    if (min_chunk == 0 || avg_chunk < min_chunk || max_chunk < avg_chunk)
        throw std::runtime_error("Invalid chunk sizes: require min <= avg <= max, min > 0");
    fs::path objects_dir = to_path(objects_dir_str);
    fs::create_directories(objects_dir);
    uint64_t file_size = static_cast<uint64_t>(fs::file_size(to_path(path)));

    std::ifstream file(to_path(path), std::ios::binary);
    if (!file) throw std::runtime_error("Cannot open file: " + path);

    CdcCutter cutter(min_chunk, avg_chunk, max_chunk, file_size);
    SHA256 whole_sha;
    SHA256 chunk_sha;
    std::vector<uint8_t> chunk_buffer;
    chunk_buffer.reserve(static_cast<size_t>(std::min<uint64_t>(max_chunk, 8ULL * 1024 * 1024)));
    uint64_t chunk_offset = 0;
    uint64_t bytes_written = 0;
    std::vector<StagedPart> parts;

    auto flush_chunk = [&]() {
        std::string hash = chunk_sha.hexdigest();
        bool written = publish_object_bytes(objects_dir, hash, chunk_buffer.data(), chunk_buffer.size());
        StagedPart part;
        part.name = hash;
        part.hash = hash;
        part.size = static_cast<uint64_t>(chunk_buffer.size());
        part.offset = chunk_offset;
        part.written = written;
        if (written) bytes_written += chunk_buffer.size();
        chunk_offset += chunk_buffer.size();
        parts.push_back(std::move(part));
        chunk_buffer.clear();
        chunk_sha = SHA256();
    };

    const size_t READ_BUF = 1 * 1024 * 1024;
    std::vector<char> buffer(READ_BUF);
    while (file) {
        file.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        std::streamsize got = file.gcount();
        if (got <= 0) break;
        size_t run_start = 0;  // start of the not-yet-hashed run within THIS read buffer
        for (std::streamsize i = 0; i < got; ++i) {
            bool cut = cutter.feed(static_cast<uint8_t>(buffer[static_cast<size_t>(i)]));
            if (cut) {
                size_t run_len = static_cast<size_t>(i + 1) - run_start;
                const uint8_t* run_ptr = reinterpret_cast<const uint8_t*>(buffer.data() + run_start);
                whole_sha.update(run_ptr, run_len);
                chunk_sha.update(run_ptr, run_len);
                chunk_buffer.insert(chunk_buffer.end(), run_ptr, run_ptr + run_len);
                run_start = static_cast<size_t>(i + 1);
                flush_chunk();
            }
        }
        if (run_start < static_cast<size_t>(got)) {
            size_t run_len = static_cast<size_t>(got) - run_start;
            const uint8_t* run_ptr = reinterpret_cast<const uint8_t*>(buffer.data() + run_start);
            whole_sha.update(run_ptr, run_len);
            chunk_sha.update(run_ptr, run_len);
            chunk_buffer.insert(chunk_buffer.end(), run_ptr, run_ptr + run_len);
        }
    }
    // Final chunk: whatever's left after the last cut (or the whole file, if it never cut
    // at all -- a file smaller than min_chunk produces exactly one chunk, same as the
    // legacy two-pass implementation's offsets={0} initial-and-only entry).
    flush_chunk();

    *out_whole_hash = whole_sha.hexdigest();
    *out_bytes_written = bytes_written;
    return parts;
}

// pybind11-facing wrapper -- same GIL-release pattern as split_and_hash_safetensors/
// chunk_and_hash_file: release only around the pure-C++ compute, build the py::dict
// afterward with the GIL held again.
py::dict stage_cdc(const std::string& path, const std::string& objects_dir,
                    uint64_t min_chunk = 512 * 1024,
                    uint64_t avg_chunk = 2ULL * 1024 * 1024,
                    uint64_t max_chunk = 8ULL * 1024 * 1024) {
    std::vector<StagedPart> parts;
    std::string whole_hash;
    uint64_t bytes_written = 0;
    {
        py::gil_scoped_release release;
        parts = stage_cdc_core_parts_only(path, objects_dir, min_chunk, avg_chunk, max_chunk,
                                           &whole_hash, &bytes_written);
    }
    py::dict result;
    result["whole_hash"] = whole_hash;
    result["bytes_written"] = bytes_written;
    py::list py_parts;
    for (auto& p : parts) {
        py::dict d;
        d["name"] = p.name;
        d["hash"] = p.hash;
        d["size"] = p.size;
        d["offset"] = p.offset;
        d["written"] = p.written;
        py_parts.append(d);
    }
    result["parts"] = py_parts;
    return result;
}


// Reads forward from `cursor` once, feeding the whole-file hash with everything and publishing each layer from `first` on as its
// own object. The file is positioned at `cursor`.
void walk_layers(std::ifstream& file, const std::string& path, const fs::path& objects_dir, const std::vector<LayerSpec>& layers,
                 size_t first, uint64_t cursor, uint64_t total_size, uint64_t buffer_cap_bytes, SHA256& whole_sha,
                 uint64_t& bytes_written, std::vector<StagedPart>& parts, uint64_t list_over) {
    const size_t READ_BUF = LIST_BLOCK;
    // The block given to the whole-file hash last is not read into again until the next one has been given to it. The
    // buffers are declared ahead of that hash's thread, so that they outlive it.
    Buffers buffers;
    const std::vector<char>* hashing = nullptr;
    av::HashAhead whole(whole_sha, total_size > 32 * READ_BUF);
    static std::atomic<uint64_t> tmp_counter{0};

    // Reads exactly `gap_size` bytes forward from the file's current position, feeding only
    // the whole-file hash -- bytes between declared layers (header alignment padding, or
    // any other gap a real safetensors file might carry) belong to no layer's own hash.
    auto consume_gap = [&](uint64_t gap_size) {
        uint64_t remaining = gap_size;
        while (remaining > 0) {
            size_t to_read = static_cast<size_t>(std::min<uint64_t>(READ_BUF, remaining));
            const auto held = buffers.next(hashing);
            std::vector<char>& buffer = *held;
            file.read(buffer.data(), static_cast<std::streamsize>(to_read));
            std::streamsize got = file.gcount();
            if (got <= 0) throw std::runtime_error("Truncated read (gap) in " + path);
            whole.feed(reinterpret_cast<const uint8_t*>(buffer.data()), static_cast<size_t>(got));
            hashing = held.get();
            remaining -= static_cast<uint64_t>(got);
        }
    };

    // Reads exactly `layer.size` bytes forward from the file's current position, feeding
    // both the whole-file hash and this layer's own hash, and either buffers them in memory
    // or streams them to a temp file depending on `buffer_cap_bytes` (see this function's
    // header comment). Publishes (or dedup-skips) the layer's CAS object once its hash is
    // final and appends its StagedPart.
    auto consume_layer = [&](const LayerSpec& layer) {
        SHA256 layer_sha;
        bool stream_to_disk = layer.size > buffer_cap_bytes;
        std::vector<uint8_t> mem_buffer;
        fs::path tmp_path;
        std::ofstream tmp_out;
        if (stream_to_disk) {
            tmp_path = objects_dir / (".stage-tmp." + std::to_string(
                std::chrono::steady_clock::now().time_since_epoch().count()) + "." +
                std::to_string(tmp_counter.fetch_add(1)));
            tmp_out.open(tmp_path, std::ios::binary | std::ios::trunc);
            if (!tmp_out) throw std::runtime_error("Cannot open temp staging file: " + tmp_path.string());
        } else {
            mem_buffer.reserve(static_cast<size_t>(layer.size));
        }

        BlockList list;
        const bool listed = list_over && layer.size > list_over;
        uint64_t remaining = layer.size;
        while (remaining > 0) {
            size_t to_read = static_cast<size_t>(std::min<uint64_t>(READ_BUF, remaining));
            const auto held = buffers.next(hashing);
            std::vector<char>& buffer = *held;
            file.read(buffer.data(), static_cast<std::streamsize>(to_read));
            std::streamsize got = file.gcount();
            if (got <= 0) {
                // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                if (stream_to_disk) {
                    tmp_out.close();
                    std::error_code ec;
                    fs::remove(tmp_path, ec);
                // GCOVR_EXCL_STOP
                }
                // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                throw std::runtime_error("Truncated read for layer '" + layer.name + "' in " + path);
                // GCOVR_EXCL_STOP
            }
            whole.feed(reinterpret_cast<const uint8_t*>(buffer.data()), static_cast<size_t>(got));
            hashing = held.get();
            if (listed) list.add(held, static_cast<size_t>(got));
            layer_sha.update(reinterpret_cast<const uint8_t*>(buffer.data()), static_cast<size_t>(got));
            if (stream_to_disk) {
                tmp_out.write(buffer.data(), got);
                if (!tmp_out) {
                    // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                    tmp_out.close();
                    std::error_code ec;
                    fs::remove(tmp_path, ec);
                    throw std::runtime_error("Failed writing temp staging file for layer '" + layer.name + "' in " + path);
                    // GCOVR_EXCL_STOP
                }
            } else {
                const uint8_t* p = reinterpret_cast<const uint8_t*>(buffer.data());
                mem_buffer.insert(mem_buffer.end(), p, p + got);
            }
            remaining -= static_cast<uint64_t>(got);
        }

        std::string hash = layer_sha.hexdigest();
        bool written;
        if (stream_to_disk) {
            tmp_out.close();
            fs::path shard_dir = objects_dir / hash.substr(0, 2);
            fs::path dest = shard_dir / hash.substr(2);
            if (fs::exists(dest)) {
                std::error_code ec;
                fs::remove(tmp_path, ec);
                written = false;
            } else {
                fs::create_directories(shard_dir);
                std::error_code ec;
                fs::rename(tmp_path, dest, ec);
                if (ec) {
                    // Same benign-race handling as publish_object_bytes: another writer
                    // published the identical content between our exists() check and this
                    // rename -- if the object is there now, that's the dedup outcome we
                    // wanted, not a failure.
                    // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
                    std::error_code rm_ec;
                    fs::remove(tmp_path, rm_ec);
                    if (!fs::exists(dest))
                        throw std::runtime_error("Failed to publish object " + hash + ": " + ec.message());
                    written = false;
                    // GCOVR_EXCL_STOP
                } else {
                    written = true;
                }
            }
        } else {
            written = publish_object_bytes(objects_dir, hash, mem_buffer.data(), mem_buffer.size());
        }
        if (written) bytes_written += layer.size;

        StagedPart part;
        part.name = layer.name;
        part.hash = hash;
        part.size = layer.size;
        part.offset = layer.abs_start;
        part.written = written;
        part.blocks = list.finish();
        parts.push_back(std::move(part));
    };

    for (size_t i = first; i < layers.size(); ++i) {
        const auto& layer = layers[i];
        if (layer.abs_start > cursor) consume_gap(layer.abs_start - cursor);
        consume_layer(layer);
        cursor = layer.abs_start + layer.size;
    }
    if (cursor < total_size) consume_gap(total_size - cursor);

    whole.wait();
}

// -- GGUF -----------------------------------------------------------------------------------------------------

// Sizes of the header piece and one piece per tensor, covering the file exactly (padding belongs to the piece before it); empty
// when the description does not fit the file. Modelled in `formal/AetherVaultFormal/GgufLayout.lean`.
std::vector<uint64_t> gguf_piece_sizes(uint64_t header_end, uint64_t alignment, uint64_t total, std::vector<uint64_t> offsets) {
    if (alignment == 0 || (alignment & (alignment - 1)) != 0 || offsets.empty() || header_end > total) return {};
    for (uint64_t offset : offsets)
        if (offset % alignment != 0 || offset >= total) return {};
    std::sort(offsets.begin(), offsets.end());
    const uint64_t pad = (alignment - header_end % alignment) % alignment;
    if (pad > total - header_end) return {};
    const uint64_t start = header_end + pad;
    std::vector<uint64_t> sizes;
    sizes.reserve(offsets.size() + 1);
    uint64_t previous = 0;
    for (uint64_t offset : offsets) {
        if (offset >= total - start || start + offset <= previous) return {};
        sizes.push_back(start + offset - previous);
        previous = start + offset;
    }
    sizes.push_back(total - previous);
    return sizes;
}

// Reads a GGUF header without ever trusting a length or count beyond what is left in the file.
class GgufReader {
public:
    GgufReader(std::ifstream& file, uint64_t total) : file_(file), total_(total) {}
    uint64_t position() const { return position_; }
    uint64_t left() const { return total_ - position_; }

    uint64_t number(unsigned bytes) {
        need(bytes);
        unsigned char raw[8] = {0};
        file_.read(reinterpret_cast<char*>(raw), bytes);
        position_ += bytes;
        uint64_t value = 0;
        for (unsigned i = bytes; i-- > 0;) value = (value << 8) | raw[i];
        return value;
    }

    void skip(uint64_t bytes) {
        need(bytes);
        if (bytes < 65536) file_.ignore(static_cast<std::streamsize>(bytes));
        else file_.seekg(static_cast<std::streamoff>(position_ + bytes));
        position_ += bytes;
    }

    std::string text(uint64_t limit) {
        const uint64_t length = number(8);
        if (length > limit) throw std::runtime_error("GGUF name is too long");
        need(length);
        std::string value(static_cast<size_t>(length), '\0');
        if (length) file_.read(&value[0], static_cast<std::streamsize>(length));
        position_ += length;
        return value;
    }

    // One metadata value of `type`; arrays may hold arrays, a few levels deep.
    void skip_value(uint32_t type, unsigned depth) {
        static const unsigned fixed[13] = {1, 1, 2, 2, 4, 4, 4, 1, 0, 0, 8, 8, 8};
        if (type > 12 || depth > 4) throw std::runtime_error("Unsupported GGUF metadata value");
        if (type == 8) {
            skip(number(8));
        } else if (type == 9) {
            const uint32_t element = static_cast<uint32_t>(number(4));
            const uint64_t count = number(8);
            if (element > 12) throw std::runtime_error("Unsupported GGUF metadata value");
            if (fixed[element]) {
                if (count > left() / fixed[element]) throw std::runtime_error("GGUF array is larger than the file");
                skip(count * fixed[element]);
            } else {
                if (count > left() / 8) throw std::runtime_error("GGUF array is larger than the file");
                for (uint64_t i = 0; i < count; ++i) skip_value(element, depth + 1);
            }
        } else {
            skip(fixed[type]);
        }
    }

private:
    void need(uint64_t bytes) {
        if (bytes > total_ - position_ || !file_) throw std::runtime_error("GGUF header is longer than the file");
    }
    std::ifstream& file_;
    uint64_t total_;
    uint64_t position_ = 0;
};

// The header piece and one layer per tensor, or an exception when the file is not a GGUF this build understands.
std::vector<LayerSpec> gguf_layers(const std::string& path) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    const uint64_t total = static_cast<uint64_t>(fs::file_size(to_path(path)));
    std::ifstream file(to_path(path), std::ios::binary);
    if (!file) throw std::runtime_error("Cannot open file: " + path);
    GgufReader in(file, total);
    if (in.number(4) != 0x46554747) throw std::runtime_error("Not a GGUF file: " + path);
    const uint64_t version = in.number(4);
    if (version != 2 && version != 3) throw std::runtime_error("Unsupported GGUF version in " + path);
    const uint64_t tensors = in.number(8);
    const uint64_t keys = in.number(8);
    // the smallest tensor entry takes 24 bytes and the smallest key 13, so larger counts cannot be true
    if (tensors > in.left() / 24 || keys > in.left() / 13) throw std::runtime_error("GGUF counts exceed the file size: " + path);
    uint64_t alignment = 32;
    for (uint64_t i = 0; i < keys; ++i) {
        const std::string key = in.text(65535);
        const uint32_t type = static_cast<uint32_t>(in.number(4));
        if (key == "general.alignment" && type == 4) alignment = in.number(4);
        else in.skip_value(type, 0);
    }
    std::vector<std::pair<uint64_t, std::string>> found;
    std::set<std::string> names{"__header__"};
    for (uint64_t i = 0; i < tensors; ++i) {
        std::string name = in.text(65535);
        const uint64_t dims = in.number(4);
        if (dims > 4) throw std::runtime_error("GGUF tensor has too many dimensions: " + path);
        in.skip(dims * 8);
        const uint64_t kind = in.number(4);
        // the ggml types `av_cli/gguf_header.py` knows; 4, 5, 31-33 and 36-38 were removed or never assigned
        if (kind > 41 || kind == 4 || kind == 5 || (kind > 30 && kind < 34) || (kind > 35 && kind < 39))
            throw std::runtime_error("Unknown GGUF tensor type in " + path);
        const uint64_t offset = in.number(8);
        if (!names.insert(name).second) throw std::runtime_error("Repeated GGUF tensor name in " + path);
        found.emplace_back(offset, std::move(name));
    }
    std::sort(found.begin(), found.end());
    std::vector<uint64_t> offsets;
    offsets.reserve(found.size());
    for (const auto& entry : found) offsets.push_back(entry.first);
    const std::vector<uint64_t> sizes = gguf_piece_sizes(in.position(), alignment, total, offsets);
    if (sizes.empty()) throw std::runtime_error("GGUF tensor offsets do not fit the file: " + path);
    std::vector<LayerSpec> layers{{"__header__", 0, sizes[0]}};
    uint64_t cursor = sizes[0];
    for (size_t i = 0; i < found.size(); ++i) {
        layers.push_back({found[i].second, cursor, sizes[i + 1]});
        cursor += sizes[i + 1];
    }
    return layers;
}

std::vector<StagedPart> stage_gguf_core_parts_only(const std::string& path, const std::string& objects_dir_str,
                                                    uint64_t buffer_cap_bytes, std::string* out_whole_hash,
                                                    uint64_t* out_bytes_written, uint64_t list_over) {
    const std::vector<LayerSpec> layers = gguf_layers(path);
    const uint64_t total_size = layers.back().abs_start + layers.back().size;
    std::ifstream file(to_path(path), std::ios::binary);
    if (!file) throw std::runtime_error("Cannot open file: " + path);
    fs::path objects_dir = to_path(objects_dir_str);
    fs::create_directories(objects_dir);
    SHA256 whole_sha;
    uint64_t bytes_written = 0;
    std::vector<StagedPart> parts;
    parts.reserve(layers.size());
    walk_layers(file, path, objects_dir, layers, 0, 0, total_size, buffer_cap_bytes, whole_sha, bytes_written, parts, list_over);
    *out_whole_hash = whole_sha.hexdigest();
    *out_bytes_written = bytes_written;
    return parts;
}

// V1.6.0 (WS4.1, second half): fused single-read staging for safetensors checkpoints --
// the counterpart to stage_cdc above, same motivation. `split_and_hash_safetensors_core`
// hashes every layer in parallel but each of its worker tasks re-opens and re-reads the
// file independently (N layers = N extra full-length seeks/reads of the shared file
// object, though never more than the file's own length combined since layers don't
// overlap); Python's own per-layer `_write_layer` in `_compute_stage_result` then reads
// the file a SECOND time, once per layer, to slice out and write each layer's bytes. This
// does the header parse, per-layer (and whole-file) hashing, AND the CAS write in ONE
// sequential pass from the front of the file to its end.
//
// Unlike stage_cdc's rolling-hash cut points (unknown until the byte that produces one is
// actually read), safetensors layer boundaries are fully known upfront from the header --
// there is no online decision to make, only a known list of [start, end) ranges to walk in
// order. That structural difference is exactly why this can be a single un-parallelized
// sequential read (once you know where every boundary is, splitting a single ifstream's
// forward progress into "gap" and "layer" spans costs nothing beyond bookkeeping) while
// still being correct -- there's no work happening per-layer that isn't already forced to
// happen once, in order, by reading the file at all.
//
// Deliberately conservative on the one case this design cannot represent: OVERLAPPING
// declared layer ranges. A single sequential pass hashes each byte into exactly one
// concurrently-open layer hash (plus the whole-file hash); two layers claiming the same
// byte would need that byte fed into two independent SHA-256 states at once, which the
// legacy fully-parallel per-layer re-read handles for free (each layer just re-reads that
// byte from its own independent file handle) but this fused path structurally can't.
// Real, adversarially-crafted safetensors headers could claim this (see
// split_and_hash_safetensors_core's own bounds-checking comment on the header being
// attacker-controllable) -- rather than pick an arbitrary "whichever layer we see it in
// first" semantic that could silently diverge from the legacy oracle, this throws and lets
// the Python caller fall back to the legacy path for that one file, exactly like stage_cdc
// falls back on any other exception.
//
// Memory envelope: a layer whose declared size is <= buffer_cap_bytes accumulates in a
// single in-memory buffer (like stage_cdc's chunk_buffer) and is published via
// publish_object_bytes once complete; a layer LARGER than the cap streams straight to
// `objects_dir/.stage-tmp.<counter>` as its bytes arrive (its hash isn't known until the
// last byte, so the final content-addressed path can't be chosen upfront) and is renamed
// into place (or discarded, on a dedup hit) only once its hash is final -- the same
// temp-then-publish shape as publish_object_bytes itself, just spread out over the read
// loop instead of one bulk write. This bounds per-file memory to `buffer_cap_bytes` times
// the number of small/medium layers concurrently in flight (at most 1 for this single
// sequential function; the "concurrently" case is multiple FILES staging in parallel via
// the Python-side worker pool, i.e. buffer_cap_bytes * pool_size in the worst case) instead
// of needing the full size of every large tensor layer in memory at once.
std::vector<StagedPart> stage_safetensors_core_parts_only(const std::string& path,
                                                           const std::string& objects_dir_str,
                                                           uint64_t buffer_cap_bytes,
                                                           std::string* out_whole_hash,
                                                           uint64_t* out_bytes_written, uint64_t list_over) {
    if (!fs::exists(to_path(path))) throw std::runtime_error("File not found: " + path);
    uint64_t total_size = static_cast<uint64_t>(fs::file_size(to_path(path)));
    if (total_size < 8) throw std::runtime_error("File too small to be a safetensors file: " + path);

    std::ifstream file(to_path(path), std::ios::binary);
    if (!file) throw std::runtime_error("Cannot open file: " + path);

    // Header parse -- identical validation to split_and_hash_safetensors_core (same
    // attacker-controllable-length guard: a malformed/hostile file must not make us
    // allocate an arbitrarily large buffer).
    uint64_t header_size = 0;
    file.read(reinterpret_cast<char*>(&header_size), 8);
    if (file.gcount() != 8) throw std::runtime_error("Failed to read header size");
    if (header_size > total_size - 8)
        throw std::runtime_error("Invalid safetensors header size (exceeds file): " + path);

    // The header is held ONCE (V1.6.3): the raw `8-byte length + JSON` bytes go straight
    // into `header_raw` (the exact bytes the __header__ pseudo-layer hashes/publishes),
    // the JSON is parsed in place from that buffer, and the parsed document is dropped as
    // soon as the layer table is built. Previously the header existed three times at
    // once (char buffer, std::string copy, raw copy) plus the DOM -- a 100 MB header
    // (large multi-shard indexes) cost 400 MB before the first tensor byte was read.
    uint64_t base_offset = 8 + header_size;
    std::vector<uint8_t> header_raw(static_cast<size_t>(base_offset));
    {
        const uint8_t* len_bytes = reinterpret_cast<const uint8_t*>(&header_size);
        std::copy(len_bytes, len_bytes + 8, header_raw.begin());
    }
    file.read(reinterpret_cast<char*>(header_raw.data() + 8), header_size);
    if (static_cast<uint64_t>(file.gcount()) != header_size)
        // GCOVR_EXCL_START I/O failure after a successful size/exists check (file changed mid-call); not reproducible deterministically
        throw std::runtime_error("Failed to read JSON header");
        // GCOVR_EXCL_STOP

    std::vector<LayerSpec> layers;
    layers.push_back({"__header__", 0, base_offset});

    {
        json header = json::parse(header_raw.begin() + 8, header_raw.end());
        for (auto& el : header.items()) {
            if (el.key() == "__metadata__") continue;
            auto& val = el.value();
            if (val.contains("data_offsets")) {
                auto offsets = val["data_offsets"];
                if (offsets.size() == 2) {
                    uint64_t start = offsets[0].get<uint64_t>();
                    uint64_t end = offsets[1].get<uint64_t>();
                    if (end < start)
                        throw std::runtime_error("Invalid data_offsets (end < start) for layer '" + el.key() + "' in " + path);
                    if (base_offset + end > total_size)
                        throw std::runtime_error("Layer '" + el.key() + "' data_offsets exceed file size in " + path);
                    layers.push_back({el.key(), base_offset + start, end - start});
                }
            }
        }
    }  // parsed header DOM freed here; only the raw bytes stay until published below

    std::sort(layers.begin(), layers.end(), [](const LayerSpec& a, const LayerSpec& b) {
        return a.abs_start < b.abs_start;
    });

    // Overlap check -- see this function's header comment for why the fused path refuses
    // rather than guessing at a semantic the legacy oracle doesn't share.
    for (size_t i = 0; i + 1 < layers.size(); ++i) {
        if (layers[i + 1].abs_start < layers[i].abs_start + layers[i].size) {
            throw std::runtime_error("Overlapping safetensors layer ranges in " + path +
                                      " (unsupported by fused staging, falls back to legacy)");
        }
    }

    fs::path objects_dir = to_path(objects_dir_str);
    fs::create_directories(objects_dir);

    SHA256 whole_sha;
    uint64_t bytes_written = 0;
    std::vector<StagedPart> parts;
    parts.reserve(layers.size());

    // The "__header__" pseudo-layer's bytes (the 8-byte length prefix + the header JSON)
    // were ALREADY consumed above to parse the header -- the ifstream's read position now
    // sits at base_offset. Hashing/publishing it must use the bytes already in memory
    // (header_buf) rather than reading from the file again, which would read the WRONG
    // bytes (whatever comes right after the header, not the header itself). This is why
    // the walk below starts at layers[1] (guaranteed to be __header__ at index 0 -- it's
    // the only layer with abs_start == 0, since every real tensor's abs_start is
    // base_offset-or-later) with cursor initialized to base_offset, not 0.
    {
        whole_sha.update(header_raw.data(), header_raw.size());
        SHA256 header_sha;
        header_sha.update(header_raw.data(), header_raw.size());
        std::string header_hash = header_sha.hexdigest();
        bool header_written = publish_object_bytes(objects_dir, header_hash, header_raw.data(), header_raw.size());
        if (header_written) bytes_written += header_raw.size();
        StagedPart header_part;
        header_part.name = "__header__";
        header_part.hash = header_hash;
        header_part.size = base_offset;
        header_part.offset = 0;
        header_part.written = header_written;
        parts.push_back(std::move(header_part));
        std::vector<uint8_t>().swap(header_raw);  // published: release before the layer walk
    }

    walk_layers(file, path, objects_dir, layers, 1, base_offset, total_size, buffer_cap_bytes, whole_sha, bytes_written, parts,
                list_over);
    *out_whole_hash = whole_sha.hexdigest();
    *out_bytes_written = bytes_written;
    return parts;
}

// pybind11-facing wrapper -- same GIL-release pattern as stage_cdc/split_and_hash_safetensors.
py::dict parts_dict(const std::vector<StagedPart>& parts, const std::string& whole_hash, uint64_t bytes_written) {
    py::dict result;
    result["whole_hash"] = whole_hash;
    result["bytes_written"] = bytes_written;
    py::list py_parts;
    for (auto& p : parts) {
        py::dict d;
        d["name"] = p.name;
        d["hash"] = p.hash;
        d["size"] = p.size;
        d["offset"] = p.offset;
        d["written"] = p.written;
        if (!p.blocks.empty()) d["blocks"] = p.blocks;
        py_parts.append(d);
    }
    result["parts"] = py_parts;
    return result;
}

py::dict stage_safetensors(const std::string& path, const std::string& objects_dir,
                            uint64_t buffer_cap_bytes = 32ULL * 1024 * 1024, uint64_t list_over = 0) {
    std::vector<StagedPart> parts;
    std::string whole_hash;
    uint64_t bytes_written = 0;
    {
        py::gil_scoped_release release;
        parts = stage_safetensors_core_parts_only(path, objects_dir, buffer_cap_bytes,
                                                   &whole_hash, &bytes_written, list_over);
    }
    return parts_dict(parts, whole_hash, bytes_written);
}

py::dict stage_gguf(const std::string& path, const std::string& objects_dir,
                    uint64_t buffer_cap_bytes = 32ULL * 1024 * 1024, uint64_t list_over = 0) {
    std::vector<StagedPart> parts;
    std::string whole_hash;
    uint64_t bytes_written = 0;
    {
        py::gil_scoped_release release;
        parts = stage_gguf_core_parts_only(path, objects_dir, buffer_cap_bytes, &whole_hash, &bytes_written, list_over);
    }
    return parts_dict(parts, whole_hash, bytes_written);
}

PYBIND11_MODULE(aether_core, m) {
    m.doc() = "Aether-Vault C++ performance core";
    // INVARIANT: `hash_file` is the canonical content-addressing hash and MUST equal the
    // plain whole-file SHA-256 (hashlib.sha256(data).hexdigest()), because the server
    // re-verifies every uploaded object against exactly that. It is bound to the sequential
    // implementation; do NOT swap in hash_file_parallel (it yields a different tree hash and
    // would break dedup, deduplication across the LFS threshold, and remote uploads).
    // V1.5.0: call_guard<gil_scoped_release> only on these four scalar-returning defs --
    // they touch no Python object inside the C++ body, so releasing the GIL for their whole
    // duration is safe and lets a Python-side ThreadPoolExecutor get real parallelism
    // calling them (previously impossible: the GIL was never released anywhere in this
    // module, so N Python threads calling into C++ fully serialized regardless of the C++
    // side's own thread pools). split_and_hash_safetensors/chunk_and_hash_file build a
    // py::list and therefore do NOT get call_guard here -- see their *_core split above for
    // why, and how they release the GIL safely around only their pure-compute portion.
    m.def("zlib_inflate",
          [](const py::bytes &data, std::size_t max_output) {  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
              return py::bytes(av::inflate::zlib_inflate(std::string(data), max_output));
          },
          py::arg("data"), py::arg("max_output"), "The native decompressor for commit payloads; raises on bad input.");  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
    m.def("json_dumps",
          [](const std::string &text, const std::string &style) {  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
              using av::pyjson::Style;
              return av::pyjson::dump(av::pyjson::Json::parse(text), style == "compact" ? Style::Compact
                                                                     : style == "indent" ? Style::Indent2
                                                                                         : Style::Spaced);
          },
          py::arg("text"), py::arg("style"), "How the native writers serialise: Python's json.dumps.");  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
    m.def("tls_backend", &av::net::tls_backend, "What secures the native transfers over https.");
    m.def("download_objects",
          [](const std::string &url, const std::map<std::string, std::string> &headers, int timeout,  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
             const std::string &objects_dir, const std::vector<std::string> &hashes,
             const std::vector<std::string> &tiny) {
              py::gil_scoped_release release;
              av::net::download_objects(av::net::parse_url(url), {headers.begin(), headers.end()}, timeout,
                                        objects_dir, hashes, {tiny.begin(), tiny.end()});
          },
          py::arg("url"), py::arg("headers"), py::arg("timeout"), py::arg("objects_dir"), py::arg("hashes"),  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
          py::arg("tiny") = std::vector<std::string>{},
          "Downloads and verifies objects over HTTP(S) into the store. Raises; finished objects stay.");
    m.def("persist_commit",
          [](const std::string &root, const std::string &hash, const std::string &compact, const std::string &pretty,  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
             const std::string &ref, const std::string &action,
             const std::vector<std::pair<std::string, std::string>> &queue) {
              py::gil_scoped_release release;
              av::commit::persist({root, hash, compact, pretty, ref, action, queue});
          },
          py::arg("root"), py::arg("hash"), py::arg("compact"), py::arg("pretty"), py::arg("ref"), py::arg("action"),  // GCOVR_EXCL_LINE unwinding code
          py::arg("queue"), "The persist step of a commit; the caller holds the repository lock.");  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
    m.def("rel_path_problem", &av::files::rel_path_problem, py::arg("rel"), py::arg("windows"),
          "Why `rel` may not be a repository path, or an empty string (av_server/relpath.py's rules).");
    m.def("assemble_file",
          [](const std::string &objects_dir, const std::string &repo_root, const std::string &rel,  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
             const std::string &file_hash, const std::vector<std::tuple<std::string, long long, long long>> &pieces) {
              std::vector<av::files::Piece> parts;
              parts.reserve(pieces.size());
              for (const auto &p : pieces) parts.push_back({std::get<0>(p), std::get<1>(p), std::get<2>(p)});
              py::gil_scoped_release release;
              av::files::assemble(objects_dir, repo_root, rel, file_hash, parts);
          },
          py::arg("objects_dir"), py::arg("repo_root"), py::arg("rel"), py::arg("file_hash"), py::arg("pieces"),  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
          "Writes one tracked file from the object store, verified, atomically. Raises without touching it.");
    m.def("hash_file", &hash_file_sequential, py::arg("path"), py::call_guard<py::gil_scoped_release>(), "Canonical whole-file SHA-256 (content-addressing object id)");
    m.def("hash_file_tree", &hash_file_parallel, py::arg("path"), py::arg("chunk_size") = 8388608, py::arg("num_threads") = 0, py::call_guard<py::gil_scoped_release>(), "Parallel chunked SHA-256 *tree* hash (NOT a canonical file hash)");
    m.def("hash_file_sequential", &hash_file_sequential, py::arg("path"), py::call_guard<py::gil_scoped_release>(), "Compute standard sequential SHA-256 hash of a file");
    m.def("hash_blocks", &hash_blocks, py::arg("path"), py::arg("offset"), py::arg("length"), py::arg("block"), py::call_guard<py::gil_scoped_release>(),
          "SHA-256 of every block of a byte range, in order: the checksum list of a large object.");
    m.def("hash_bytes", &hash_bytes, py::arg("data"), py::call_guard<py::gil_scoped_release>(), "Compute SHA-256 hash of byte string");
    m.def("hash_and_copy_blocks", &hash_and_copy_blocks, py::arg("src_path"), py::arg("dest_path"), py::call_guard<py::gil_scoped_release>(),
          "hash_and_copy plus the SHA-256 of every 1 MiB block, from the same single read");
    m.def("hash_and_copy", &hash_and_copy, py::arg("src_path"), py::arg("dest_path"), py::call_guard<py::gil_scoped_release>(),
          "Read src_path once, hashing and writing to dest_path in the same pass. Returns "
          "the canonical whole-file SHA-256 (identical to hash_file for the same bytes). "
          "Caller is responsible for dest_path being a temp file it atomically publishes.");
    m.def("_hash_bytes_split", &hash_bytes_split, py::arg("data"), py::arg("splits"), py::call_guard<py::gil_scoped_release>(),
          "TEST-ONLY, no stability promise: SHA-256 over `data` fed through update() in the "
          "given call-size splits (any leftover feeds as one final call). Backs the V1.5.0 "
          "bulk-update rewrite's randomized-split property test.");
    m.def("compare_metadata", &compare_metadata, py::arg("path"), py::arg("expected_size"), py::arg("expected_mtime_ns"), "Fast comparison of file size and modification time");
    m.def("get_file_metadata", &get_file_metadata, py::arg("path"), "Get file size and modification time (nanoseconds)");
    m.def("split_and_hash_safetensors", &split_and_hash_safetensors, py::arg("path"), "Parse and hash Safetensors layers");
    m.def("stage_cdc", &stage_cdc, py::arg("path"), py::arg("objects_dir"),
          py::arg("min_chunk") = 512 * 1024, py::arg("avg_chunk") = 2ULL * 1024 * 1024,
          py::arg("max_chunk") = 8ULL * 1024 * 1024,
          "V1.6.0: fused single-read staging for CDC-chunked files -- one sequential pass "
          "computes the whole-file hash, cuts and hashes each chunk, AND publishes each "
          "chunk directly to objects_dir (skipping already-existing objects), instead of "
          "chunk_and_hash_file's two read passes plus a separate Python-side write pass. "
          "Returns {\"whole_hash\", \"bytes_written\", \"parts\": [{\"name\",\"hash\","
          "\"size\",\"offset\",\"written\"}]}. Boundary-identical to chunk_and_hash_file "
          "(same CdcCutter) -- see tests/test_core.py's determinism tests against it as "
          "the oracle.");
    m.def("stage_safetensors", &stage_safetensors, py::arg("path"), py::arg("objects_dir"),
          py::arg("buffer_cap_bytes") = 32ULL * 1024 * 1024, py::arg("list_over") = 0,
          "V1.6.0: fused single-read staging for safetensors files -- one sequential pass "
          "parses the header, hashes each layer (and the whole file), AND publishes each "
          "layer directly to objects_dir (skipping already-existing objects), instead of "
          "split_and_hash_safetensors's parallel per-layer re-reads plus a separate "
          "Python-side per-layer write pass. A layer larger than buffer_cap_bytes streams "
          "straight to a temp file instead of buffering in memory. Throws on overlapping "
          "declared layer ranges (the caller should fall back to split_and_hash_safetensors "
          "for that file). Returns {\"whole_hash\", \"bytes_written\", \"parts\": "
          "[{\"name\",\"hash\",\"size\",\"offset\",\"written\"}]} in file order -- "
          "byte-identical to split_and_hash_safetensors's per-layer hashes -- see "
          "tests/test_core.py's determinism tests against it as the oracle.");
    m.def("split_and_hash_gguf", &split_and_hash_gguf, py::arg("path"), "Parse and hash GGUF layers (header plus one per tensor)");
    m.def("stage_gguf", &stage_gguf, py::arg("path"), py::arg("objects_dir"),
          py::arg("buffer_cap_bytes") = 32ULL * 1024 * 1024, py::arg("list_over") = 0, "stage_safetensors for GGUF files; the pieces cover the file exactly");
    m.def("gguf_layout", [](uint64_t header_end, uint64_t alignment, uint64_t total, const std::vector<uint64_t>& offsets) -> py::object {
        const std::vector<uint64_t> sizes = gguf_piece_sizes(header_end, alignment, total, offsets);
        if (sizes.empty()) return py::none();
        return py::cast(sizes);
    }, py::arg("header_end"), py::arg("alignment"), py::arg("total"), py::arg("offsets"));  // GCOVR_EXCL_LINE gcov puts the unreachable unwinding code here
    m.def("ungroup", [](const py::bytes& block, unsigned stride, const std::string& backend) -> py::bytes {
        char* data = nullptr;
        Py_ssize_t size = 0;
        PyBytes_AsStringAndSize(block.ptr(), &data, &size);
        std::string out(static_cast<size_t>(size), '\0');
        bool done;
        {
            py::gil_scoped_release release;
            done = av_ungroup(reinterpret_cast<const uint8_t*>(data), reinterpret_cast<uint8_t*>(out.data()),
                              static_cast<size_t>(size), stride, backend.c_str());
        }
        if (!done) throw std::invalid_argument("this build or processor has no '" + backend + "' byte ungrouping for stride " +
                                               std::to_string(stride));
        return py::bytes(out);
    }, py::arg("block"), py::arg("stride"), py::arg("backend") = "auto", "Inverse of objcodec.group");
    m.def("ungroup_backend", [] { return std::string(av_ungroup_backend()); });
    m.def("chunk_and_hash_file", &chunk_and_hash_file, py::arg("path"),
          py::arg("min_chunk") = 512 * 1024, py::arg("avg_chunk") = 2ULL * 1024 * 1024,
          py::arg("max_chunk") = 8ULL * 1024 * 1024,
          "Content-defined chunking (gear-hash cut points) + parallel SHA-256 per chunk. "
          "Format-agnostic dedup for opaque checkpoint files (.pt/.pth/.ckpt). Returns "
          "[{hash, size, offset}] in file order.");
    m.def("set_max_threads", &set_max_threads, py::arg("n"),
          "Size the shared C++ thread pool used by hash_file_tree/split_and_hash_safetensors/"
          "chunk_and_hash_file. n<=0 means auto (hardware_concurrency()). Call only from the "
          "CLI's single main thread before any hashing/chunking call -- see shared_pool()'s "
          "comment. This is the C++ end of AV_THREADS/--threads.");
    m.def("get_max_threads", &get_max_threads, "Currently configured thread count (0 = auto, capped at 16).");
    m.def("release_pool", &release_pool,
          "Frees the shared thread pool's OS threads and their read buffers. Safe only "
          "between calls, never while a hashing/chunking call is in flight elsewhere -- the "
          "next such call transparently recreates the pool. Intended for an idle daemon "
          "(V1.6.0) to give memory back without exiting the process.");
    m.def("hash_backend", &hash_backend,
          "Name of the currently selected SHA-256 backend: \"sha-ni\", \"arm-sha2\", or "
          "\"scalar\". Resolved once per process (first hash call), honoring "
          "AV_SHA256_BACKEND, unless changed via set_hash_backend().");
    m.def("set_hash_backend", &set_hash_backend, py::arg("name"),
          "Test/diagnostic hook: forces the SHA-256 backend by name (\"auto\"/\"scalar\"/"
          "\"sha-ni\"/\"arm-sha2\") for the rest of the process. Returns False (backend left "
          "unchanged) if the name is unknown, unsupported by this CPU, or fails its "
          "correctness self-test -- never raises, since a hashing path this central must "
          "never hard-fail on a bad diagnostic request.");
}
