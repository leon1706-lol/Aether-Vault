// Dokany callbacks that answer the plain cases of a read-only mount from the index, without the interpreter: attributes,
// listings and opening or closing an existing file. Everything else (another disposition, a name that is not in the index
// exactly as asked, a stream, a virtual entry, a mount that is going away) goes to the Python callback it replaces, so
// Python stays the judge of every error and special case. `adapters/windows.py` attaches these.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <cstdint>
#include <cwchar>
#include <map>
#include <memory>
#include <shared_mutex>
#include <string>
#include <vector>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#endif

#include "define.h"
#include "served.h"
#include "win_path.h"

namespace py = pybind11;

#ifdef _WIN32
namespace {

// The head of DOKAN_OPTIONS and DOKAN_FILE_INFO (Dokany 2); `global` carries the mount's number.
struct OptionsHead { uint16_t version; uint8_t single; uint32_t options; uint64_t global; };
struct FileInfo {
    uint64_t context, dokan_context;
    OptionsHead* options;
    void* processing;
    uint32_t pid;
    uint8_t is_directory, delete_pending, paging, synchronous, nocache, write_to_end;
};

using CreateFn = long(__stdcall*)(const wchar_t*, void*, unsigned long, unsigned long, unsigned long, unsigned long, unsigned long, FileInfo*);
using NameFn = void(__stdcall*)(const wchar_t*, FileInfo*);
using InformationFn = long(__stdcall*)(const wchar_t*, BY_HANDLE_FILE_INFORMATION*, FileInfo*);
using FillFn = int(__stdcall*)(WIN32_FIND_DATAW*, FileInfo*);
using FindFn = long(__stdcall*)(const wchar_t*, FillFn, FileInfo*);

constexpr unsigned long FILE_OPEN_ONLY = 1, CREATE_DISPOSITION = 2;
constexpr unsigned long DIRECTORY_WANTED = 0x1, NON_DIRECTORY_WANTED = 0x40;
constexpr unsigned long WRITE_ACCESS = 0x2 | 0x4 | 0x40000000 | 0x10000000;

struct Mounted : avserve::Served {
    using Served::Served;
    FILETIME time{};
    CreateFn create = nullptr;
    NameFn cleanup = nullptr, close = nullptr;
    InformationFn information = nullptr;
    FindFn find = nullptr;
};

std::shared_mutex served_lock;
// Never destroyed: an entry holds Python objects, which must not be released after the interpreter is gone.
auto& served = *new std::map<uint64_t, std::shared_ptr<Mounted>>();

std::shared_ptr<Mounted> of(const FileInfo* info) {
    std::shared_lock<std::shared_mutex> guard(served_lock);
    const auto found = served.find(info->options->global);
    return found == served.end() ? nullptr : found->second;
}

uint64_t resolve(const Mounted& mount, const wchar_t* name) {
    std::string path;
    return avwin::to_path(name, path) ? mount.resolve(path) : 0;
}

uint64_t resolve_unchanged(const Mounted& mount, const wchar_t* name) {
    std::string path;
    return avwin::to_path(name, path) ? mount.resolve_unchanged(path) : 0;
}

template <class Data>
void describe(const Mounted& mount, const avix::Row& row, Data& out) {
    const bool folder = row.kind == avix::DIR_KIND;
    out.dwFileAttributes = folder ? FILE_ATTRIBUTE_DIRECTORY : mount.writable ? FILE_ATTRIBUTE_NORMAL : FILE_ATTRIBUTE_READONLY;
    out.ftCreationTime = out.ftLastAccessTime = out.ftLastWriteTime = mount.time;
    const uint64_t size = folder ? 0 : row.size;
    out.nFileSizeHigh = static_cast<DWORD>(size >> 32);
    out.nFileSizeLow = static_cast<DWORD>(size);
}

long __stdcall on_create(const wchar_t* name, void* security, unsigned long access, unsigned long attributes, unsigned long share,
                      unsigned long disposition, unsigned long options, FileInfo* info) {
    const std::shared_ptr<Mounted> mount = of(info);
    if (!mount) return static_cast<long>(0xC000000DL);  // STATUS_INVALID_PARAMETER: the mount is gone
    try {
        if (!mount->writable && disposition == FILE_OPEN_ONLY && !(access & WRITE_ACCESS) && mount->table->state == avhost::ACTIVE) {
            if (const uint64_t ino = resolve(*mount, name)) {
                if (mount->index.row(ino).kind == avix::DIR_KIND) {
                    if (!(options & NON_DIRECTORY_WANTED)) {
                        info->is_directory = 1;
                        return 0;
                    }
                } else if (!(options & DIRECTORY_WANTED)) {
                    if (const uint64_t handle = mount->table->open(ino, info->pid)) {
                        info->context = handle;
                        return 0;
                    }
                }
            }
        }
    } catch (...) {  // GCOVR_EXCL_LINE a damaged index or no memory: the Python path answers
    }
    return mount->create(name, security, access, attributes, share, disposition, options, info);
}

void __stdcall on_cleanup(const wchar_t* name, FileInfo* info) {
    const std::shared_ptr<Mounted> mount = of(info);
    if (!mount) return;
    if (mount->writable || info->delete_pending) return mount->cleanup(name, info);
    if (info->context) mount->table->quiesce(info->context);
}

void __stdcall on_close(const wchar_t* name, FileInfo* info) {
    const std::shared_ptr<Mounted> mount = of(info);
    if (!mount) return;
    if (mount->writable) return mount->close(name, info);
    if (info->context) {
        // what the compiled read path served of this file is accounted in Python
        if (fastread_armed(info->options->global, info->context)) return mount->close(name, info);
        mount->table->release(info->context);
        info->context = 0;
    }
}

long __stdcall on_information(const wchar_t* name, BY_HANDLE_FILE_INFORMATION* out, FileInfo* info) {
    const std::shared_ptr<Mounted> mount = of(info);
    if (!mount) return static_cast<long>(0xC000000DL);
    try {
        if (const uint64_t ino = resolve_unchanged(*mount, name)) {
            describe(*mount, mount->index.row(ino), *out);
            out->nNumberOfLinks = 1;
            out->nFileIndexLow = static_cast<DWORD>(ino);
            return 0;
        }
    } catch (...) {  // GCOVR_EXCL_LINE a damaged index: the Python path answers
    }
    return mount->information(name, out, info);
}

long __stdcall on_find(const wchar_t* name, FillFn fill, FileInfo* info) {
    const std::shared_ptr<Mounted> mount = of(info);
    if (!mount) return static_cast<long>(0xC000000DL);
    try {
        const uint64_t ino = mount->plain_listing ? resolve_unchanged(*mount, name) : 0;
        if (ino) {
            const avix::Row folder = mount->index.row(ino);
            if (folder.kind == avix::DIR_KIND) {
                // every name is converted before the first is handed over, so a fallback never lists an entry twice
                std::vector<WIN32_FIND_DATAW> entries(folder.children);
                bool whole = true;
                for (uint32_t i = 0; whole && i < folder.children; ++i) {
                    const avix::Row row = mount->index.row(uint64_t(folder.first) + i);
                    const std::string_view bytes = mount->index.name(row);
                    WIN32_FIND_DATAW& data = entries[i];
                    data = WIN32_FIND_DATAW{};
                    whole = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(), static_cast<int>(bytes.size()),
                                                data.cFileName, MAX_PATH - 1) > 0;
                    describe(*mount, row, data);
                }
                if (whole) {
                    for (WIN32_FIND_DATAW& data : entries) fill(&data, info);
                    return 0;
                }
            }
        }
    } catch (...) {  // GCOVR_EXCL_LINE a damaged index or no memory: the Python path answers
    }
    return mount->find(name, fill, info);
}

template <class Fn>
Fn pointer(const std::map<std::string, uintptr_t>& fallbacks, const char* name) {
    return reinterpret_cast<Fn>(fallbacks.at(name));
}

}  // namespace
#endif

void define_dokany(py::module_& m) {
#ifdef _WIN32
    // Serves mount `number` (the fast read path's) and returns the entry points to put in the place of `fallbacks`.
    m.def("dokan_attach", [](uint64_t number, std::shared_ptr<avhost::Table> table, py::buffer index, uint64_t filetime,
                             bool plain_listing, bool writable, const std::map<std::string, uintptr_t>& fallbacks) {
        auto made = std::make_shared<Mounted>(std::move(index));
        made->table = std::move(table);
        made->time.dwLowDateTime = static_cast<DWORD>(filetime);
        made->time.dwHighDateTime = static_cast<DWORD>(filetime >> 32);
        made->plain_listing = plain_listing;
        made->writable = writable;
        made->create = pointer<CreateFn>(fallbacks, "ZwCreateFile");
        made->cleanup = pointer<NameFn>(fallbacks, "Cleanup");
        made->close = pointer<NameFn>(fallbacks, "CloseFile");
        made->information = pointer<InformationFn>(fallbacks, "GetFileInformation");
        made->find = pointer<FindFn>(fallbacks, "FindFiles");
        std::unique_lock<std::shared_mutex> guard(served_lock);
        served[number] = std::move(made);
        return std::map<std::string, uintptr_t>{
            {"ZwCreateFile", reinterpret_cast<uintptr_t>(&on_create)}, {"Cleanup", reinterpret_cast<uintptr_t>(&on_cleanup)},
            {"CloseFile", reinterpret_cast<uintptr_t>(&on_close)},
            {"GetFileInformation", reinterpret_cast<uintptr_t>(&on_information)},
            {"FindFiles", reinterpret_cast<uintptr_t>(&on_find)}};
    });
    m.def("dokan_detach", [](uint64_t number) {
        std::unique_lock<std::shared_mutex> guard(served_lock);
        served.erase(number);
    });
#else
    (void)m;
#endif
}
