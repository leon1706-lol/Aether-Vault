// av_driver._fastread: answers mount reads of already verified bytes without the interpreter.
//
// Python arms a program's open file with the cached files that hold its verified pieces. A read that lies wholly inside armed
// pieces is served here; every other read goes to the Python callback, which fetches, checks and arms. An arming lasts a few
// seconds, so a right that was taken away ends soon; `drain` hands back what was read, for receipts and read-ahead.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <utility>
#include <unordered_map>
#include <vector>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/types.h>
#include <unistd.h>
#endif

namespace py = pybind11;

namespace {

using Clock = std::chrono::steady_clock;
constexpr size_t MAX_RANGES = 4096;

class File {
public:
#ifdef _WIN32
    explicit File(const std::wstring& path)
        : handle_(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr)) {}
    ~File() { if (ok()) CloseHandle(handle_); }
    bool ok() const { return handle_ != INVALID_HANDLE_VALUE; }
    bool read(char* out, uint32_t count, uint64_t at) const {
        while (count) {
            OVERLAPPED where{};
            where.Offset = static_cast<DWORD>(at);
            where.OffsetHigh = static_cast<DWORD>(at >> 32);
            DWORD got = 0;
            if (!ReadFile(handle_, out, count, &got, &where) || got == 0) return false;
            out += got, at += got, count -= got;
        }
        return true;
    }
private:
    HANDLE handle_;
#else
    explicit File(const std::string& path) : handle_(::open(path.c_str(), O_RDONLY | O_CLOEXEC)) {}
    ~File() { if (ok()) ::close(handle_); }
    bool ok() const { return handle_ >= 0; }
    bool read(char* out, uint32_t count, uint64_t at) const {
        while (count) {
            const ssize_t got = ::pread(handle_, out, count, static_cast<off_t>(at));
            if (got <= 0) return false;
            out += got, at += static_cast<uint64_t>(got), count -= static_cast<uint32_t>(got);
        }
        return true;
    }
private:
    int handle_;
#endif
public:
    File(const File&) = delete;
    File& operator=(const File&) = delete;
};

struct Segment {
    uint64_t start, length;
    std::shared_ptr<File> file;
};

struct Step {
    size_t index;
    uint64_t at;
    uint32_t count;
};

// The parts of armed segments (sorted, not overlapping) that hold [offset, offset+length) of a file of `size` bytes;
// false when a byte of it is in none of them. The same rule as `rules/fastpath.py`.
template <typename Segments>
bool plan(const Segments& segments, uint64_t size, uint64_t offset, uint64_t length, std::vector<Step>& steps) {
    if (offset >= size) return true;
    uint64_t end = offset + std::min(length, size - offset);
    auto next = std::upper_bound(segments.begin(), segments.end(), offset,
                                 [](uint64_t at, const auto& s) { return at < s.start; });
    size_t i = next == segments.begin() ? 0 : static_cast<size_t>(next - segments.begin()) - 1;
    while (offset < end) {
        if (i >= segments.size()) return false;
        const auto& s = segments[i];
        if (offset < s.start || offset >= s.start + s.length) return false;
        const uint64_t count = std::min(end, s.start + s.length) - offset;
        steps.push_back({i, offset - s.start, static_cast<uint32_t>(count)});
        offset += count, ++i;
    }
    return true;
}

struct Open {
    uint64_t size = 0;
    std::vector<Segment> segments;
    Clock::time_point until;
    std::mutex stats;
    std::vector<std::pair<uint64_t, uint64_t>> ranges;  // (offset, length) read since the last drain
    uint64_t served = 0, reads = 0;
};

struct Mount {
    uintptr_t fallback = 0;
    std::shared_mutex lock;  // held shared while a read copies, so that `drain` waits for it
    std::unordered_map<uint64_t, std::unique_ptr<Open>> opens;
};

std::shared_mutex table_lock;
std::unordered_map<uint64_t, std::shared_ptr<Mount>> table;
uint64_t last_mount = 0;

std::shared_ptr<Mount> find(uint64_t mount) {
    std::shared_lock<std::shared_mutex> guard(table_lock);
    const auto found = table.find(mount);
    return found == table.end() ? nullptr : found->second;
}

// Serves the read from armed pieces. False: the caller must ask Python.
bool serve(Mount& mount, uint64_t context, uint64_t offset, uint32_t length, char* out, uint32_t& done) {
    std::shared_lock<std::shared_mutex> guard(mount.lock);
    const auto found = mount.opens.find(context);
    if (found == mount.opens.end()) return false;
    Open& open = *found->second;
    if (Clock::now() >= open.until) return false;
    std::vector<Step> steps;
    if (!plan(open.segments, open.size, offset, length, steps)) return false;
    uint32_t total = 0;
    for (const Step& step : steps) {
        if (!open.segments[step.index].file->read(out + total, step.count, step.at)) return false;
        total += step.count;
    }
    if (total) {
        std::lock_guard<std::mutex> counting(open.stats);
        if (!open.ranges.empty() && open.ranges.back().first + open.ranges.back().second == offset) {
            open.ranges.back().second += total;
        } else if (open.ranges.size() < MAX_RANGES) {
            open.ranges.emplace_back(offset, total);
        } else {
            return false;  // Python drains the list, then reads go on here
        }
        open.served += total;
        ++open.reads;
    }
    done = total;
    return true;
}

#ifdef _WIN32
// The head of DOKAN_OPTIONS and DOKAN_FILE_INFO (Dokany 2); `global` carries the mount's number.
struct DokanOptionsHead { uint16_t version; uint8_t single; uint32_t options; uint64_t global; };
struct DokanFileInfoHead { uint64_t context; uint64_t dokan_context; DokanOptionsHead* options; };
using DokanRead = long(__stdcall*)(const wchar_t*, void*, unsigned long, unsigned long*, long long, DokanFileInfoHead*);

long __stdcall dokan_read(const wchar_t* name, void* buffer, unsigned long length, unsigned long* done, long long offset,
                          DokanFileInfoHead* info) {
    const std::shared_ptr<Mount> mount = find(info->options->global);
    if (!mount) return static_cast<long>(0xC000000DL);  // STATUS_INVALID_PARAMETER: the mount is gone
    try {
        uint32_t got = 0;
        if (offset >= 0 && serve(*mount, info->context, static_cast<uint64_t>(offset), length, static_cast<char*>(buffer), got)) {
            *done = got;
            return 0;
        }
    } catch (...) {  // GCOVR_EXCL_LINE out of memory and the like: the Python path answers
    }
    return reinterpret_cast<DokanRead>(mount->fallback)(name, buffer, length, done, offset, info);
}
#endif

// libfuse passes no per-mount value to a read without linking to it, so each mount gets its own entry point. The open
// file's number sits in `struct fuse_file_info` at an offset the binding knows.
constexpr size_t FUSE_SLOTS = 64;
using FuseRead = int (*)(const char*, char*, size_t, int64_t, void*);

struct Slot {
    std::atomic<uint64_t> mount{0};
    size_t handle_at = 0;
};
Slot slots[FUSE_SLOTS];

int fuse_read(size_t slot, const char* path, char* buffer, size_t size, int64_t offset, void* info) {
    const std::shared_ptr<Mount> mount = find(slots[slot].mount.load());
    if (!mount) return -107;  // ENOTCONN: the mount is gone
    try {
        uint64_t context = 0;
        std::memcpy(&context, static_cast<const char*>(info) + slots[slot].handle_at, sizeof context);
        uint32_t got = 0;
        const uint32_t asked = static_cast<uint32_t>(std::min<size_t>(size, 1u << 30));
        if (offset >= 0 && serve(*mount, context, static_cast<uint64_t>(offset), asked, buffer, got)) {
            return static_cast<int>(got);
        }
    } catch (...) {  // GCOVR_EXCL_LINE out of memory: the Python path answers
    }
    return reinterpret_cast<FuseRead>(mount->fallback)(path, buffer, size, offset, info);
}

template <size_t N>
int fuse_entry(const char* path, char* buffer, size_t size, int64_t offset, void* info) {
    return fuse_read(N, path, buffer, size, offset, info);
}

template <size_t... N>
constexpr std::array<FuseRead, sizeof...(N)> fuse_entries(std::index_sequence<N...>) {
    return {&fuse_entry<N>...};
}
const auto FUSE_ENTRIES = fuse_entries(std::make_index_sequence<FUSE_SLOTS>{});

}  // namespace

PYBIND11_MODULE(_fastread, m) {
    m.doc() = "Reads of verified bytes for mounts, without the interpreter.";

    m.def("mount", [](uintptr_t fallback) {
        auto made = std::make_shared<Mount>();
        made->fallback = fallback;
        std::unique_lock<std::shared_mutex> guard(table_lock);
        table.emplace(++last_mount, std::move(made));
        return last_mount;
    }, py::arg("fallback") = 0);

    // The address of a FUSE read entry point for this mount; 0 when all entry points are taken.
    m.def("fuse_read_address", [](uint64_t mount, size_t handle_at) -> uintptr_t {
        std::unique_lock<std::shared_mutex> guard(table_lock);
        for (size_t slot = 0; slot < FUSE_SLOTS; ++slot) {
            if (slots[slot].mount.load() == 0) {
                slots[slot].handle_at = handle_at;
                slots[slot].mount.store(mount);
                return reinterpret_cast<uintptr_t>(FUSE_ENTRIES[slot]);
            }
        }
        return 0;
    });

    m.def("unmount", [](uint64_t mount) {
        std::unique_lock<std::shared_mutex> guard(table_lock);
        table.erase(mount);
        for (auto& slot : slots) {
            uint64_t taken = mount;
            slot.mount.compare_exchange_strong(taken, 0);
        }
    }, py::call_guard<py::gil_scoped_release>());

    // Adds the piece [start, start+length) of an open file, held by `path`. The first piece starts the arming, which ends
    // `seconds` later for all of them.
    m.def("arm", [](uint64_t mount, uint64_t context, uint64_t size, uint64_t start, uint64_t length,
#ifdef _WIN32
                    const std::wstring& path,
#else
                    const std::string& path,
#endif
                    double seconds) {
        auto file = std::make_shared<File>(path);
        const std::shared_ptr<Mount> found = find(mount);
        if (!found || !file->ok() || !length || start + length > size) return false;
        std::unique_lock<std::shared_mutex> guard(found->lock);
        auto& open = found->opens[context];
        if (!open) {
            open = std::make_unique<Open>();
            open->size = size;
            open->until = Clock::now() + std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(seconds));
        }
        auto& segments = open->segments;
        const auto next = std::lower_bound(segments.begin(), segments.end(), start,
                                           [](const Segment& s, uint64_t at) { return s.start < at; });
        if (next != segments.end() && next->start == start) return true;
        if ((next != segments.end() && start + length > next->start) ||
            (next != segments.begin() && std::prev(next)->start + std::prev(next)->length > start)) {
            return false;
        }
        segments.insert(next, Segment{start, length, std::move(file)});
        return true;
    });

    // (ranges read, bytes served, reads) since the last call. `drop` also forgets the armed pieces, after reads in flight ended.
    m.def("drain", [](uint64_t mount, uint64_t context, bool drop) {
        std::vector<std::pair<uint64_t, uint64_t>> ranges;
        uint64_t served = 0, reads = 0;
        if (const std::shared_ptr<Mount> found = find(mount)) {
            py::gil_scoped_release release;
            std::unique_lock<std::shared_mutex> guard(found->lock);
            const auto open = found->opens.find(context);
            if (open != found->opens.end()) {
                ranges.swap(open->second->ranges);
                served = open->second->served, reads = open->second->reads;
                open->second->served = open->second->reads = 0;
                if (drop) found->opens.erase(open);
            }
        }
        return py::make_tuple(ranges, served, reads);
    }, py::arg("mount"), py::arg("context"), py::arg("drop") = false);

    // What a mount's read callback would get from the armed pieces: the bytes, or None when Python has to answer.
    m.def("read", [](uint64_t mount, uint64_t context, uint64_t offset, uint32_t length) -> py::object {
        const std::shared_ptr<Mount> found = find(mount);
        if (!found) return py::none();
        std::string out(length, '\0');
        uint32_t done = 0;
        bool served;
        {
            py::gil_scoped_release release;
            served = serve(*found, context, offset, length, out.empty() ? nullptr : &out[0], done);
        }
        if (!served) return py::none();
        return py::bytes(out.data(), done);
    });

    m.def("plan", [](const std::vector<std::pair<uint64_t, uint64_t>>& pieces, uint64_t size, uint64_t offset,
                     uint64_t length) -> py::object {
        struct Piece { uint64_t start, length; };
        std::vector<Piece> segments;
        for (const auto& [start, count] : pieces) segments.push_back({start, count});
        std::vector<Step> steps;
        if (!plan(segments, size, offset, length, steps)) return py::none();
        py::list out;
        for (const Step& step : steps) out.append(py::make_tuple(step.index, step.at, step.count));
        return out;
    });

    m.def("dokan_read_address", []() -> uintptr_t {
#ifdef _WIN32
        return reinterpret_cast<uintptr_t>(&dokan_read);
#else
        return 0;
#endif
    });
}
