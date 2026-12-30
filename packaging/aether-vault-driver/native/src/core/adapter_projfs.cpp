// ProjFS callbacks that answer listings and placeholders of a mount from the index, without the interpreter. ProjFS mounts are
// read-only; file bytes, notifications and every name the index does not have exactly go to the Python callbacks
// (`adapters/projfs.py` attaches these). The mount is found by the number ProjFS hands back as the instance context.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <shared_mutex>
#include <string>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <projectedfslib.h>  // types only: nothing of it is linked
#endif

#include "define.h"
#include "served.h"
#include "win_path.h"

namespace py = pybind11;

#ifdef _WIN32
namespace {

using MatchFn = BOOLEAN(WINAPI*)(PCWSTR, PCWSTR);
using CompareFn = int(WINAPI*)(PCWSTR, PCWSTR);
using FillFn = HRESULT(WINAPI*)(PCWSTR, PRJ_FILE_BASIC_INFO*, PRJ_DIR_ENTRY_BUFFER_HANDLE);
using WriteFn = HRESULT(WINAPI*)(PRJ_NAMESPACE_VIRTUALIZATION_CONTEXT, PCWSTR, const PRJ_PLACEHOLDER_INFO*, UINT32);
using EndFn = HRESULT(CALLBACK*)(const PRJ_CALLBACK_DATA*, const GUID*);
using GetFn = HRESULT(CALLBACK*)(const PRJ_CALLBACK_DATA*, const GUID*, PCWSTR, PRJ_DIR_ENTRY_BUFFER_HANDLE);
using PlaceholderFn = HRESULT(CALLBACK*)(const PRJ_CALLBACK_DATA*);

using Key = std::array<uint8_t, sizeof(GUID)>;

struct Scan {
    bool python = false;  // Python answers this enumeration to its end
    std::vector<std::pair<std::wstring, uint64_t>> entries;
    size_t at = 0;
};

struct Mounted : avserve::Served {
    using Served::Served;
    int64_t time = 0;  // a FILETIME
    MatchFn match = nullptr;
    CompareFn compare = nullptr;
    FillFn fill = nullptr;
    WriteFn write = nullptr;
    EndFn end = nullptr;
    GetFn get = nullptr;
    PlaceholderFn placeholder = nullptr;
    std::atomic<bool> draining{false};
    std::atomic<int64_t> last_call{0};  // steady milliseconds; 0: never
    std::mutex lock;
    std::map<Key, Scan> scans;
    std::set<std::wstring> placed;  // what these callbacks put into the folder, removed again at the unmount
};

std::shared_mutex mounts_lock;
// Never destroyed: an entry holds Python objects, which must not be released after the interpreter is gone.
auto& mounts = *new std::map<uint64_t, std::shared_ptr<Mounted>>();
uint64_t last_number = 0;

int64_t now_ms() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

std::shared_ptr<Mounted> at(const void* number) {
    std::shared_lock<std::shared_mutex> guard(mounts_lock);
    const auto found = mounts.find(static_cast<uint64_t>(reinterpret_cast<uintptr_t>(number)));
    return found == mounts.end() ? nullptr : found->second;
}

std::shared_ptr<Mounted> called(const PRJ_CALLBACK_DATA* data) {
    std::shared_ptr<Mounted> mount = at(data->InstanceContext);
    if (mount) mount->last_call.store(now_ms(), std::memory_order_relaxed);
    return mount;
}

Key key_of(const GUID* id) {
    Key key{};
    std::memcpy(key.data(), id, key.size());
    return key;
}

PRJ_FILE_BASIC_INFO describe(const Mounted& mount, const avix::Row& row) {
    const bool folder = row.kind == avix::DIR_KIND;
    PRJ_FILE_BASIC_INFO info{};
    info.IsDirectory = folder;
    info.FileSize = folder ? 0 : static_cast<int64_t>(row.size);
    info.CreationTime.QuadPart = info.LastAccessTime.QuadPart = info.LastWriteTime.QuadPart = info.ChangeTime.QuadPart = mount.time;
    info.FileAttributes = folder ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_READONLY;
    return info;
}

// The names of a folder the index answers, filtered and sorted as Windows does; false when Python has to list it.
bool list(const Mounted& mount, const wchar_t* path, const wchar_t* expression, Scan& scan) {
    std::string relative;
    if (!mount.plain_listing || !avwin::to_path(path ? path : L"", relative)) return false;
    const uint64_t ino = mount.resolve_unchanged(relative);
    if (!ino) return false;
    const avix::Row folder = mount.index.row(ino);
    if (folder.kind != avix::DIR_KIND) return false;
    const wchar_t* pattern = expression && *expression ? expression : L"*";
    std::wstring name;
    for (uint32_t i = 0; i < folder.children; ++i) {
        const uint64_t child = uint64_t(folder.first) + i;
        if (!avwin::from_utf8(mount.index.name(mount.index.row(child)), name)) return false;
        if (mount.match(name.c_str(), pattern)) scan.entries.emplace_back(name, child);
    }
    std::sort(scan.entries.begin(), scan.entries.end(),
              [&](const auto& a, const auto& b) { return mount.compare(a.first.c_str(), b.first.c_str()) < 0; });
    return true;
}

HRESULT CALLBACK start_entry(const PRJ_CALLBACK_DATA* data, const GUID* id) {
    const std::shared_ptr<Mounted> mount = called(data);
    if (!mount) return HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED);
    std::lock_guard<std::mutex> guard(mount->lock);
    mount->scans.erase(key_of(id));
    return S_OK;
}

HRESULT CALLBACK end_entry(const PRJ_CALLBACK_DATA* data, const GUID* id) {
    const std::shared_ptr<Mounted> mount = called(data);
    if (!mount) return HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED);
    bool python = false;
    {
        std::lock_guard<std::mutex> guard(mount->lock);
        const auto found = mount->scans.find(key_of(id));
        if (found != mount->scans.end()) {
            python = found->second.python;
            mount->scans.erase(found);
        }
    }
    return python ? mount->end(data, id) : S_OK;
}

HRESULT CALLBACK get_entry(const PRJ_CALLBACK_DATA* data, const GUID* id, PCWSTR expression, PRJ_DIR_ENTRY_BUFFER_HANDLE buffer) {
    const std::shared_ptr<Mounted> mount = called(data);
    if (!mount) return HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED);
    try {
        std::unique_lock<std::mutex> guard(mount->lock);
        const Key key = key_of(id);
        auto found = mount->scans.find(key);
        if (found == mount->scans.end() || (data->Flags & PRJ_CB_DATA_FLAG_ENUM_RESTART_SCAN)) {
            Scan made;
            made.python = !list(*mount, data->FilePathName, expression, made);
            found = mount->scans.insert_or_assign(key, std::move(made)).first;
        }
        Scan& scan = found->second;
        if (scan.python) {
            guard.unlock();
            return mount->get(data, id, expression, buffer);
        }
        for (uint32_t added = 0; scan.at < scan.entries.size();) {
            const auto& entry = scan.entries[scan.at];
            PRJ_FILE_BASIC_INFO info = describe(*mount, mount->index.row(entry.second));
            const HRESULT result = mount->fill(entry.first.c_str(), &info, buffer);
            if (result != S_OK) {
                if (added || result != HRESULT_FROM_WIN32(ERROR_INSUFFICIENT_BUFFER)) break;
                return result;
            }
            ++scan.at;
            ++added;
            if (data->Flags & PRJ_CB_DATA_FLAG_ENUM_RETURN_SINGLE_ENTRY) break;
        }
        return S_OK;
    } catch (...) {  // GCOVR_EXCL_START a damaged index or no memory: Windows gets an error, never an exception
        return HRESULT_FROM_WIN32(ERROR_GEN_FAILURE);
    }  // GCOVR_EXCL_STOP
}

HRESULT CALLBACK placeholder_entry(const PRJ_CALLBACK_DATA* data) {
    const std::shared_ptr<Mounted> mount = called(data);
    if (!mount) return HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED);
    if (mount->draining.load()) return HRESULT_FROM_WIN32(ERROR_ACCESS_DENIED);
    try {
        std::string relative;
        const uint64_t ino = data->FilePathName && avwin::to_path(data->FilePathName, relative) ? mount->resolve(relative) : 0;
        if (!ino) return mount->placeholder(data);
        PRJ_PLACEHOLDER_INFO info{};
        info.FileBasicInfo = describe(*mount, mount->index.row(ino));
        const HRESULT result = mount->write(data->NamespaceVirtualizationContext, data->FilePathName, &info, sizeof info);
        if (result == S_OK) {
            std::lock_guard<std::mutex> guard(mount->lock);
            mount->placed.insert(data->FilePathName);
        }
        return result;
    } catch (...) {  // GCOVR_EXCL_START a damaged index or no memory: Windows gets an error, never an exception
        return HRESULT_FROM_WIN32(ERROR_GEN_FAILURE);
    }  // GCOVR_EXCL_STOP
}

std::shared_ptr<Mounted> numbered(uint64_t number) {
    return at(reinterpret_cast<const void*>(static_cast<uintptr_t>(number)));
}

}  // namespace
#endif

void define_projfs(py::module_& m) {
#ifdef _WIN32
    // Serves a new mount and returns (its number, which ProjFS must get as the instance context, and the callbacks to put in
    // the place of `fallbacks`). `functions` are the addresses of the ProjFS calls these use.
    m.def("projfs_attach", [](std::shared_ptr<avhost::Table> table, py::buffer index, int64_t filetime, bool plain_listing,
                              const std::map<std::string, uintptr_t>& fallbacks, const std::map<std::string, uintptr_t>& functions) {
        auto made = std::make_shared<Mounted>(std::move(index));
        made->table = std::move(table);
        made->time = filetime;
        made->plain_listing = plain_listing;
        made->end = reinterpret_cast<EndFn>(fallbacks.at("End"));
        made->get = reinterpret_cast<GetFn>(fallbacks.at("Get"));
        made->placeholder = reinterpret_cast<PlaceholderFn>(fallbacks.at("Placeholder"));
        made->match = reinterpret_cast<MatchFn>(functions.at("FileNameMatch"));
        made->compare = reinterpret_cast<CompareFn>(functions.at("FileNameCompare"));
        made->fill = reinterpret_cast<FillFn>(functions.at("FillDirEntryBuffer"));
        made->write = reinterpret_cast<WriteFn>(functions.at("WritePlaceholderInfo"));
        uint64_t number = 0;
        {
            std::unique_lock<std::shared_mutex> guard(mounts_lock);
            number = ++last_number;
            mounts[number] = std::move(made);
        }
        const std::map<std::string, uintptr_t> entries{{"Start", reinterpret_cast<uintptr_t>(&start_entry)},
                                                       {"End", reinterpret_cast<uintptr_t>(&end_entry)},
                                                       {"Get", reinterpret_cast<uintptr_t>(&get_entry)},
                                                       {"Placeholder", reinterpret_cast<uintptr_t>(&placeholder_entry)}};
        return std::make_pair(number, entries);
    });
    m.def("projfs_detach", [](uint64_t number) {
        std::unique_lock<std::shared_mutex> guard(mounts_lock);
        mounts.erase(number);
    });
    // From now on no new placeholder: the unmount waits for Windows to stop asking.
    m.def("projfs_drain", [](uint64_t number) {
        if (const auto mount = numbered(number)) mount->draining.store(true);
    });
    // Seconds since these callbacks were last asked; a very large number when they never were.
    m.def("projfs_idle", [](uint64_t number) {
        const auto mount = numbered(number);
        const int64_t last = mount ? mount->last_call.load() : 0;
        return last ? static_cast<double>(now_ms() - last) / 1000.0 : 1e18;
    });
    m.def("projfs_placed", [](uint64_t number) {
        std::vector<std::wstring> paths;
        if (const auto mount = numbered(number)) {
            std::lock_guard<std::mutex> guard(mount->lock);
            paths.assign(mount->placed.begin(), mount->placed.end());
        }
        return paths;
    });
#else
    (void)m;
#endif
}
