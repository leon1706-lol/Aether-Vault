// libfuse callbacks (3 on Linux, the version 2 API of FUSE-T and macFUSE on macOS) that answer the plain cases of a mount from the index, without the interpreter: attributes, listings,
// and opening or releasing an unchanged file of a read-only mount. Everything else goes to the Python callback it replaces
// (`adapters/linux.py` attaches these). libfuse passes no per-mount value without linking to it, so each mount gets its own
// entry points, as the compiled read path does.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <array>
#include <vector>
#include <utility>

#if defined(__linux__) || defined(__APPLE__)
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#endif

#include "define.h"
#include "served.h"

namespace py = pybind11;

#if defined(__linux__) || defined(__APPLE__)
namespace {

// The two APIs differ in the arguments of `getattr`, `readdir` and its filler.
#ifdef __APPLE__
#define AV_INFO_PARAM
#define AV_INFO
#define AV_FILL_PARAM
#define AV_FILL
#define AV_FLAGS_PARAM
#define AV_FLAGS
using GetattrFn = int (*)(const char*, struct stat*);
using FillFn = int (*)(void*, const char*, const struct stat*, off_t);
using ReaddirFn = int (*)(const char*, void*, FillFn, off_t, void*);
#else
#define AV_INFO_PARAM , void* info
#define AV_INFO , info
#define AV_FILL_PARAM , int
#define AV_FILL , 0
#define AV_FLAGS_PARAM , int flags
#define AV_FLAGS , flags
using GetattrFn = int (*)(const char*, struct stat*, void*);
using FillFn = int (*)(void*, const char*, const struct stat*, off_t, int);
using ReaddirFn = int (*)(const char*, void*, FillFn, off_t, void*, int);
#endif
using HandleFn = int (*)(const char*, void*);

// The head of `struct fuse_context`: who asks.
struct ContextHead { void* fuse; uid_t uid; gid_t gid; pid_t pid; };
using ContextFn = ContextHead* (*)();

struct Mounted : avserve::Served {
    using Served::Served;
    uint64_t number = 0;  // the compiled read path's mount
    size_t handle_at = 0;  // where the file number sits in `struct fuse_file_info`
    struct timespec time{};
    uid_t uid = 0;
    gid_t gid = 0;
    ContextFn context = nullptr;
    GetattrFn getattr = nullptr;
    ReaddirFn readdir = nullptr;
    HandleFn open = nullptr, release = nullptr;
};

constexpr size_t SLOTS = 64;
std::shared_mutex slots_lock;
// Never destroyed: an entry holds Python objects, which must not be released after the interpreter is gone.
auto& slots = *new std::map<size_t, std::shared_ptr<Mounted>>();

std::shared_ptr<Mounted> at(size_t slot) {
    std::shared_lock<std::shared_mutex> guard(slots_lock);
    const auto found = slots.find(slot);
    return found == slots.end() ? nullptr : found->second;
}

void describe(const Mounted& mount, const avix::Row& row, struct stat& out) {
    const bool folder = row.kind == avix::DIR_KIND;
    std::memset(&out, 0, sizeof out);
    out.st_mode = folder ? S_IFDIR | (mount.writable ? 0755u : 0555u) : S_IFREG | (mount.writable ? 0644u : 0444u);
    out.st_nlink = folder ? 2 : 1;
    out.st_size = folder ? 0 : static_cast<off_t>(row.size);
    out.st_uid = mount.uid;
    out.st_gid = mount.gid;
#ifdef __APPLE__
    out.st_mtimespec = out.st_atimespec = out.st_ctimespec = mount.time;
#else
    out.st_mtim = out.st_atim = out.st_ctim = mount.time;
#endif
}

int getattr_at(size_t slot, const char* path, struct stat* out AV_INFO_PARAM) {
    const std::shared_ptr<Mounted> mount = at(slot);
    if (!mount) return -ENOTCONN;
    try {
        if (const uint64_t ino = mount->resolve_unchanged(path)) {
            describe(*mount, mount->index.row(ino), *out);
            return 0;
        }
    } catch (...) {  // GCOVR_EXCL_LINE a damaged index or no memory: the Python path answers
    }
    return mount->getattr(path, out AV_INFO);
}

int readdir_at(size_t slot, const char* path, void* buffer, FillFn fill, off_t offset, void* info AV_FLAGS_PARAM) {
    const std::shared_ptr<Mounted> mount = at(slot);
    if (!mount) return -ENOTCONN;
    try {
        const uint64_t ino = mount->plain_listing ? mount->resolve_unchanged(path) : 0;
        if (ino) {
            const avix::Row folder = mount->index.row(ino);
            if (folder.kind == avix::DIR_KIND) {
                // every name is read before the first is handed over, so a fallback never lists an entry twice
                std::vector<std::pair<std::string, mode_t>> names{{".", S_IFDIR}, {"..", S_IFDIR}};
                for (uint32_t i = 0; i < folder.children; ++i) {
                    const avix::Row child = mount->index.row(uint64_t(folder.first) + i);
                    names.emplace_back(std::string(mount->index.name(child)), child.kind == avix::DIR_KIND ? S_IFDIR : S_IFREG);
                }
                struct stat type;
                std::memset(&type, 0, sizeof type);
                for (const auto& [name, kind] : names) {
                    type.st_mode = kind;  // the type goes with the name, so that a scan needs no `stat` for each one
                    if (fill(buffer, name.c_str(), &type, 0 AV_FILL)) break;
                }
                return 0;
            }
        }
    } catch (...) {  // GCOVR_EXCL_LINE a damaged index or no memory: the Python path answers
    }
    return mount->readdir(path, buffer, fill, offset, info AV_FLAGS);
}

int open_at(size_t slot, const char* path, void* info) {
    const std::shared_ptr<Mounted> mount = at(slot);
    if (!mount) return -ENOTCONN;
    int flags = 0;
    std::memcpy(&flags, info, sizeof flags);  // the first member of `struct fuse_file_info`
    try {
        const bool reading = !(flags & (O_ACCMODE | O_CREAT | O_TRUNC | O_APPEND));
        if (reading && !mount->writable && mount->table->state == avhost::ACTIVE) {
            const uint64_t ino = mount->resolve(path);
            if (ino && mount->index.row(ino).kind == avix::FILE_KIND) {
                const uint32_t pid = mount->context ? static_cast<uint32_t>(mount->context()->pid) : 0;
                if (const uint64_t handle = mount->table->open(ino, pid)) {
                    std::memcpy(static_cast<char*>(info) + mount->handle_at, &handle, sizeof handle);
                    return 0;
                }
            }
        }
    } catch (...) {  // GCOVR_EXCL_LINE a damaged index or no memory: the Python path answers
    }
    return mount->open(path, info);
}

int release_at(size_t slot, const char* path, void* info) {
    const std::shared_ptr<Mounted> mount = at(slot);
    if (!mount) return -ENOTCONN;
    uint64_t handle = 0;
    std::memcpy(&handle, static_cast<const char*>(info) + mount->handle_at, sizeof handle);
    // what the compiled read path served of this file is accounted in Python; a writable folder's handles are Python's
    if (mount->writable || fastread_armed(mount->number, handle)) return mount->release(path, info);
    mount->table->release(handle);
    return 0;
}

template <size_t N> int getattr_entry(const char* path, struct stat* out AV_INFO_PARAM) { return getattr_at(N, path, out AV_INFO); }
template <size_t N> int readdir_entry(const char* path, void* buffer, FillFn fill, off_t offset, void* info AV_FLAGS_PARAM) {
    return readdir_at(N, path, buffer, fill, offset, info AV_FLAGS);
}
template <size_t N> int open_entry(const char* path, void* info) { return open_at(N, path, info); }
template <size_t N> int release_entry(const char* path, void* info) { return release_at(N, path, info); }

struct Entries {
    GetattrFn getattr;
    ReaddirFn readdir;
    HandleFn open, release;
};

template <size_t... N>
constexpr std::array<Entries, sizeof...(N)> entries(std::index_sequence<N...>) {
    return {Entries{&getattr_entry<N>, &readdir_entry<N>, &open_entry<N>, &release_entry<N>}...};
}
const auto ENTRIES = entries(std::make_index_sequence<SLOTS>{});

}  // namespace
#endif

void define_fuse(py::module_& m) {
#if defined(__linux__) || defined(__APPLE__)
    // Serves mount `number` of the compiled read path and returns the entry points to put in the place of `fallbacks`;
    // empty when all entry points are taken.
    m.def("fuse_attach", [](uint64_t number, std::shared_ptr<avhost::Table> table, py::buffer index, double timestamp,
                            uint32_t uid, uint32_t gid, size_t handle_at, bool plain_listing, bool writable,
                            uintptr_t context, const std::map<std::string, uintptr_t>& fallbacks) {
        std::map<std::string, uintptr_t> made_entries;
        auto made = std::make_shared<Mounted>(std::move(index));
        made->table = std::move(table);
        made->number = number;
        made->handle_at = handle_at;
        const auto nanoseconds = static_cast<int64_t>(timestamp * 1e9);
        made->time.tv_sec = static_cast<time_t>(nanoseconds / 1000000000);
        made->time.tv_nsec = static_cast<long>(nanoseconds % 1000000000);
        made->uid = uid;
        made->gid = gid;
        made->plain_listing = plain_listing;
        made->writable = writable;
        made->context = reinterpret_cast<ContextFn>(context);
        made->getattr = reinterpret_cast<GetattrFn>(fallbacks.at("getattr"));
        made->readdir = reinterpret_cast<ReaddirFn>(fallbacks.at("readdir"));
        made->open = reinterpret_cast<HandleFn>(fallbacks.at("open"));
        made->release = reinterpret_cast<HandleFn>(fallbacks.at("release"));
        std::unique_lock<std::shared_mutex> guard(slots_lock);
        for (size_t slot = 0; slot < SLOTS; ++slot) {
            if (slots.count(slot)) continue;
            slots[slot] = std::move(made);
            // a plain array first: building the map from it leaves no unwinding code for gcov to book to these lines
            const std::pair<const char*, uintptr_t> built[] = {
                {"getattr", reinterpret_cast<uintptr_t>(ENTRIES[slot].getattr)},
                {"readdir", reinterpret_cast<uintptr_t>(ENTRIES[slot].readdir)},
                {"open", reinterpret_cast<uintptr_t>(ENTRIES[slot].open)},
                {"release", reinterpret_cast<uintptr_t>(ENTRIES[slot].release)}};
            made_entries.insert(std::begin(built), std::end(built));
            break;
        }
        return made_entries;
    });
    m.def("fuse_detach", [](uint64_t number) {
        std::unique_lock<std::shared_mutex> guard(slots_lock);
        for (auto one = slots.begin(); one != slots.end();) one = one->second->number == number ? slots.erase(one) : std::next(one);
    });
#else
    (void)m;
#endif
}
