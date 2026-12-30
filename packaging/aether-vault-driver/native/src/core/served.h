// What a compiled adapter reads of one mount: the index, and the names a writable folder has changed since.
#pragma once

#include <pybind11/pybind11.h>

#include <cstdint>
#include <memory>
#include <string>
#include <string_view>
#include <utility>

#include "host.h"
#include "tree_index.h"

namespace avserve {

constexpr uint64_t ROOT = 1;

struct Served {
    explicit Served(pybind11::buffer source)
        : owner(std::move(source)), view(owner.request()),
          index(static_cast<const uint8_t*>(view.ptr), static_cast<size_t>(view.size * view.itemsize)) {}

    pybind11::buffer owner;
    pybind11::buffer_info view;
    avix::Index index;
    std::shared_ptr<avhost::Table> table;
    bool plain_listing = true;  // false: the mount adds names the index does not have
    bool writable = false;      // files are opened by Python, and only unchanged entries are answered here

    // The inode of a '/'-separated path whose every name is in the index exactly as written and unchanged in the folder;
    // 0 when Python has to look. `walked` receives the path as the folder writes it.
    uint64_t resolve(std::string_view path, std::string* walked = nullptr) const {
        if (table->forgotten()) return 0;
        const bool differs = table->differs();
        uint64_t ino = ROOT;
        std::string so_far;
        for (size_t at = 0; at < path.size();) {
            size_t end = path.find('/', at);
            if (end == std::string_view::npos) end = path.size();
            if (end > at) {
                const std::string_view name = path.substr(at, end - at);
                ino = index.child(ino, name);
                if (!ino) return 0;
                if (differs) {
                    if (!so_far.empty()) so_far += '/';
                    so_far += name;
                    if (table->name_changed(so_far)) return 0;
                }
            }
            at = end + 1;
        }
        if (walked) *walked = std::move(so_far);
        return ino;
    }

    // For attributes and listings: a folder whose names changed is Python's, as its time is.
    uint64_t resolve_unchanged(std::string_view path) const {
        std::string walked;
        const uint64_t ino = resolve(path, &walked);
        if (ino && table->differs() && index.row(ino).kind == avix::DIR_KIND && table->folder_changed(walked)) return 0;
        return ino;
    }
};

}  // namespace avserve
