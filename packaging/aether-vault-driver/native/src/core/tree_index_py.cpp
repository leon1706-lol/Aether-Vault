// Python's view of the mount index: `build` gives the bytes `mountindex.build` gives, `Index` reads them without Python.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <string>
#include <utility>
#include <vector>

#include "define.h"
#include "tree_index.h"

namespace py = pybind11;

namespace {

int nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    throw std::invalid_argument("not a digest the index can hold");
}

std::string raw_digest(py::handle value) {
    const auto hex = value.cast<std::string>();
    if (hex.size() != 64) throw std::invalid_argument("not a digest the index can hold");
    std::string out(32, '\0');
    for (size_t i = 0; i < 32; ++i) out[i] = static_cast<char>(nibble(hex[2 * i]) * 16 + nibble(hex[2 * i + 1]));
    return out;
}

std::optional<std::string> raw_optional(py::handle value) {
    if (value.is_none()) return std::nullopt;
    return raw_digest(value);
}

std::string text(py::handle value) {
    Py_ssize_t length = 0;
    const char* bytes = PyUnicode_AsUTF8AndSize(value.ptr(), &length);
    if (!bytes) throw py::error_already_set();  // a name that is no text (a lone surrogate)
    return {bytes, static_cast<size_t>(length)};
}

py::str hex(const std::string& raw) {
    static const char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(raw.size() * 2);
    for (const unsigned char c : raw) out.push_back(digits[c >> 4]), out.push_back(digits[c & 15]);
    return py::str(out);
}

py::object hex_optional(const std::optional<std::string>& raw) {
    if (!raw) return py::none();
    return hex(*raw);
}

// The bytes stay where Python keeps them (a memory map); the view holds them as long as this object lives.
class View {
public:
    explicit View(const py::buffer& data) : held_(data.request()), index_(static_cast<const uint8_t*>(held_.ptr),
                                                                          static_cast<size_t>(held_.size * held_.itemsize)) {}
    const avix::Index& index() const { return index_; }

private:
    py::buffer_info held_;
    avix::Index index_;
};

}  // namespace

void define_tree_index(py::module_& m) {
    m.def("index_build", [](const py::handle& commit, double timestamp, const py::iterable& files, const std::string& meta) {
        std::vector<avix::File> found;
        for (const py::handle item : files) {
            const auto pair = item.cast<py::tuple>();
            const py::handle entry = pair[1];
            avix::File file;
            file.path = text(pair[0]);
            file.size = entry.attr("size").cast<uint64_t>();
            file.entry.digest = raw_digest(entry.attr("hash"));
            file.entry.blocks = raw_optional(entry.attr("blocks"));
            file.entry.type = text(entry.attr("type"));
            file.entry.kind = text(entry.attr("kind"));
            for (const py::handle each : entry.attr("pieces")) {
                file.entry.pieces.push_back({raw_digest(each.attr("digest")), each.attr("offset").cast<uint64_t>(),
                                             each.attr("size").cast<uint64_t>(), text(each.attr("name")),
                                             raw_optional(each.attr("blocks"))});
            }
            found.push_back(std::move(file));
        }
        const std::string raw = raw_digest(commit);
        std::string out;
        {
            py::gil_scoped_release release;
            out = avix::build(raw, timestamp, found, meta);
        }
        return py::bytes(out);
    });

    py::class_<View>(m, "Index")
        .def(py::init<const py::buffer&>())
        .def("row", [](const View& v, uint64_t ino) {
            const avix::Row r = v.index().row(ino);
            return py::make_tuple(r.parent, r.name_at, r.name_len, r.kind, 0, r.children, r.first, 0, r.size, r.entry_at);
        })
        .def("child", [](const View& v, uint64_t parent, const std::string& name) -> py::object {
            const uint64_t found = v.index().child(parent, name);
            if (!found) return py::none();
            return py::int_(found);
        })
        .def("entry", [](const View& v, uint64_t ino) {
            const avix::Entry found = v.index().entry(v.index().row(ino));
            py::list pieces;
            for (const avix::Piece& piece : found.pieces) {
                pieces.append(py::make_tuple(hex(piece.digest), piece.offset, piece.size, py::str(piece.name),
                                             hex_optional(piece.blocks)));
            }
            return py::make_tuple(hex(found.digest), hex_optional(found.blocks), py::str(found.type), py::str(found.kind), pieces);
        });
}
