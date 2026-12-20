// The whole-file hash of staging runs on its own thread, beside the per-layer hash and the write of the same block.
#pragma once

#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <thread>

#include "sha256.h"

namespace av {

class HashAhead {
public:
    // `parallel` false hashes in the caller: a small file is done before a thread would have started.
    HashAhead(SHA256 &sha, bool parallel) : sha_(sha) {
        if (parallel) worker_ = std::thread([this] { run(); });
    }
    ~HashAhead() {
        if (!worker_.joinable()) return;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            stop_ = true;
        }
        changed_.notify_all();
        worker_.join();
    }
    HashAhead(const HashAhead &) = delete;

    // Returns once the previous block is hashed; `data` must stay unchanged until the next call of this or `wait`.
    void feed(const uint8_t *data, std::size_t size) {
        if (!worker_.joinable()) {
            sha_.update(data, size);
            return;
        }
        std::unique_lock<std::mutex> lock(mutex_);
        changed_.wait(lock, [this] { return !data_; });
        data_ = data;
        size_ = size;
        changed_.notify_all();
    }

    void wait() {
        std::unique_lock<std::mutex> lock(mutex_);
        changed_.wait(lock, [this] { return !data_; });
    }

private:
    void run() {
        std::unique_lock<std::mutex> lock(mutex_);
        for (;;) {
            changed_.wait(lock, [this] { return data_ || stop_; });
            if (!data_) return;
            const uint8_t *data = data_;
            std::size_t size = size_;
            lock.unlock();
            sha_.update(data, size);
            lock.lock();
            data_ = nullptr;
            changed_.notify_all();
        }
    }

    SHA256 &sha_;
    std::thread worker_;
    std::mutex mutex_;
    std::condition_variable changed_;
    const uint8_t *data_ = nullptr;
    std::size_t size_ = 0;
    bool stop_ = false;
};

}  // namespace av
