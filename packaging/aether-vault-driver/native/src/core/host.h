// The open files of one mount and its unmount protocol, shared by Python (`fs/nativehost.py`) and the compiled adapters.
// The protocol functions are the twins of `av_driver/rules/mountstate.py`.
#pragma once

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace avhost {

constexpr int ACTIVE = 0, DRAINING = 1, UNMOUNTED = 2;

inline bool may_start_read(int state) { return state == ACTIVE; }

inline int begin_unmount(int state, bool dirty, bool discard) {
    return state == ACTIVE && (!dirty || discard) ? DRAINING : state;
}

inline std::pair<int, int64_t> finish_unmount(int state, int64_t running, bool deadline_passed) {
    if (state != DRAINING) return {state, running};
    if (running == 0 || deadline_passed) return {UNMOUNTED, 0};
    return {state, running};
}

class Table {
public:
    std::atomic<int> state{ACTIVE};

    // A writable folder: the names that no longer are what the version's index says. Only ever grows; `forget` gives the
    // index up as a whole (the folder moved to another version, or a restore point replaced everything).
    void changed(const std::string& path) {
        std::lock_guard<std::mutex> guard(lock_);
        names_.insert(path);
        const std::string parent = above(path);
        folders_.insert(parent);
        folders_.insert(above(parent));  // its listing shows the folder's time
        differs_ = true;
    }
    void forget() { forgotten_ = true; }
    bool forgotten() const { return forgotten_; }
    bool differs() const { return differs_; }

    bool name_changed(const std::string& path) const {
        std::lock_guard<std::mutex> guard(lock_);
        return names_.count(path) != 0;
    }
    // Whether the folder `path` holds other names than in the version, which also moves its time.
    bool folder_changed(const std::string& path) const {
        std::lock_guard<std::mutex> guard(lock_);
        return folders_.count(path) != 0;
    }

    // A new handle for the file `ino`, or 0 when the mount takes no new reads.
    uint64_t open(uint64_t ino, uint32_t pid = 0) {
        std::lock_guard<std::mutex> guard(lock_);
        if (!may_start_read(state)) return 0;
        open_.emplace(++last_, Open{ino, pid, false});
        return last_;
    }

    void release(uint64_t handle) {
        std::lock_guard<std::mutex> guard(lock_);
        open_.erase(handle);
    }

    // The program closed its file but the system may still use the handle: it stays usable and no longer counts.
    void quiesce(uint64_t handle) {
        std::lock_guard<std::mutex> guard(lock_);
        const auto found = open_.find(handle);
        if (found != open_.end()) found->second.quiet = true;
    }

    void set_pid(uint64_t handle, uint32_t pid) {
        std::lock_guard<std::mutex> guard(lock_);
        const auto found = open_.find(handle);
        if (found != open_.end()) found->second.pid = pid;
    }

    std::optional<uint64_t> ino(uint64_t handle) const {
        std::lock_guard<std::mutex> guard(lock_);
        const auto found = open_.find(handle);
        if (found == open_.end()) return std::nullopt;
        return found->second.ino;
    }

    uint32_t pid(uint64_t handle) const {
        std::lock_guard<std::mutex> guard(lock_);
        const auto found = open_.find(handle);
        return found == open_.end() ? 0 : found->second.pid;
    }

    size_t open_count() const {
        std::lock_guard<std::mutex> guard(lock_);
        return static_cast<size_t>(std::count_if(open_.begin(), open_.end(), [](const auto& one) { return !one.second.quiet; }));
    }

    // The processes that hold a file open now, in order.
    std::vector<uint32_t> pids() const {
        std::vector<uint32_t> found;
        {
            std::lock_guard<std::mutex> guard(lock_);
            for (const auto& [handle, open] : open_)
                if (!open.quiet && open.pid) found.push_back(open.pid);
        }
        std::sort(found.begin(), found.end());
        found.erase(std::unique(found.begin(), found.end()), found.end());
        return found;
    }

private:
    static std::string above(const std::string& path) {
        const size_t cut = path.rfind('/');
        return cut == std::string::npos ? std::string() : path.substr(0, cut);
    }

    struct Open {
        uint64_t ino;
        uint32_t pid;
        bool quiet;
    };
    mutable std::mutex lock_;
    std::unordered_map<uint64_t, Open> open_;
    std::unordered_set<std::string> names_, folders_;
    std::atomic<bool> differs_{false}, forgotten_{false};
    uint64_t last_ = 0;
};

}  // namespace avhost
