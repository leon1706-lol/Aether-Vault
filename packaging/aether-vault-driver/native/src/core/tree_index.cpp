#include "tree_index.h"

#include <algorithm>
#include <cstring>
#include <stdexcept>
#include <unordered_map>

namespace avix {
namespace {

[[noreturn]] void damaged(const std::string& why) { throw std::invalid_argument(why); }

template <typename T>
T get(const uint8_t* at) {
    T value = 0;
    for (size_t i = 0; i < sizeof(T); ++i) value = static_cast<T>(value | (static_cast<uint64_t>(at[i]) << (8 * i)));
    return value;
}

template <typename T>
void put(std::string& out, T value) {
    for (size_t i = 0; i < sizeof(T); ++i) out.push_back(static_cast<char>((static_cast<uint64_t>(value) >> (8 * i)) & 0xff));
}

void put_text(std::string& out, std::string_view text) {
    if (text.size() > 0xffff) damaged("a name is too long for the index");
    put<uint16_t>(out, static_cast<uint16_t>(text.size()));
    out.append(text);
}

void put_digest(std::string& out, const std::string& raw) {
    if (raw.size() != 32) damaged("not a digest the index can hold");  // GCOVR_EXCL_LINE Python hands over 32 bytes
    out.append(raw);
}

void put_optional(std::string& out, const std::optional<std::string>& raw) {
    out.push_back(raw ? '\x01' : '\x00');
    if (raw) put_digest(out, *raw);
}

void put_entry(std::string& out, const Entry& found) {
    put_digest(out, found.digest);
    put_optional(out, found.blocks);
    put_text(out, found.type);
    put_text(out, found.kind);
    put<uint32_t>(out, static_cast<uint32_t>(found.pieces.size()));
    for (const Piece& piece : found.pieces) {
        put_digest(out, piece.digest);
        put<uint64_t>(out, piece.offset);
        put<uint64_t>(out, piece.size);
        put_text(out, piece.name);
        put_optional(out, piece.blocks);
    }
}

void pad(std::string& out) { out.append((8 - out.size() % 8) % 8, '\0'); }

struct Building {
    uint32_t parent = 0, depth = 0;
    std::string_view name;
    const File* file = nullptr;
    std::vector<uint32_t> children;  // indices into the building list
};

// Byte order of the path's parts, as Python compares tuples of names.
bool before(std::string_view a, std::string_view b) {
    const size_t n = std::min(a.size(), b.size());
    for (size_t i = 0; i < n; ++i) {
        const unsigned char x = a[i] == '/' ? 0 : static_cast<unsigned char>(a[i]);
        const unsigned char y = b[i] == '/' ? 0 : static_cast<unsigned char>(b[i]);
        if (x != y) return x < y;
    }
    return a.size() < b.size();
}

}  // namespace

std::string build(std::string_view commit, double timestamp, const std::vector<File>& files, std::string_view meta) {
    if (commit.size() != 32) damaged("not a digest the index can hold");  // GCOVR_EXCL_LINE Python hands over 32 bytes
    // The folders, then every node ordered by (depth, path): inodes are that order.
    std::vector<Building> nodes(1);
    std::unordered_map<std::string_view, uint32_t> folders{{std::string_view(), 0}};
    std::vector<std::string_view> paths{std::string_view()};
    for (const File& file : files) {
        const std::string_view path = file.path;
        uint32_t parent = 0, depth = 0;
        size_t start = 0;
        for (size_t at = path.find('/'); at != std::string_view::npos; at = path.find('/', start)) {
            const std::string_view prefix = path.substr(0, at);
            auto found = folders.find(prefix);
            ++depth;
            if (found == folders.end()) {
                found = folders.emplace(prefix, static_cast<uint32_t>(nodes.size())).first;
                nodes.push_back({parent, depth, path.substr(start, at - start), nullptr, {}});
                paths.push_back(prefix);
            }
            parent = found->second;
            start = at + 1;
        }
        nodes.push_back({parent, depth + 1, path.substr(start), &file, {}});
        paths.push_back(path);
    }
    std::vector<uint32_t> order(nodes.size());
    for (uint32_t i = 0; i < order.size(); ++i) order[i] = i;
    std::sort(order.begin() + 1, order.end(), [&](uint32_t a, uint32_t b) {
        return nodes[a].depth != nodes[b].depth ? nodes[a].depth < nodes[b].depth : before(paths[a], paths[b]);
    });
    std::vector<uint32_t> ino_of(nodes.size());
    for (uint32_t i = 0; i < order.size(); ++i) ino_of[order[i]] = i + 1;
    for (size_t i = 1; i < order.size(); ++i) nodes[nodes[order[i]].parent].children.push_back(order[i]);

    std::string rows, names, entries;
    uint64_t total = 0, count_files = 0;
    rows.reserve(nodes.size() * NODE_SIZE);
    for (const uint32_t index : order) {
        const Building& node = nodes[index];
        uint64_t entry_at = 0, size = 0;
        if (node.file) {
            entry_at = entries.size();
            put_entry(entries, node.file->entry);
            size = node.file->size;
            ++count_files;
            total = size > UINT64_MAX - total ? UINT64_MAX : total + size;
        }
        const uint32_t first = node.children.empty() ? 0 : ino_of[node.children.front()];
        put<uint32_t>(rows, index ? ino_of[node.parent] : 1);
        put<uint32_t>(rows, static_cast<uint32_t>(names.size()));
        if (node.name.size() > 0xffff) damaged("a name is too long for the index");
        put<uint16_t>(rows, static_cast<uint16_t>(node.name.size()));
        put<uint8_t>(rows, node.file ? FILE_KIND : DIR_KIND);
        put<uint8_t>(rows, 0);
        put<uint32_t>(rows, static_cast<uint32_t>(node.children.size()));
        put<uint32_t>(rows, first);
        put<uint32_t>(rows, 0);
        put<uint64_t>(rows, size);
        put<uint64_t>(rows, entry_at);
        names.append(node.name);
    }

    const uint64_t names_len = names.size(), entries_len = entries.size();
    pad(names);
    pad(entries);
    const uint64_t names_at = HEADER_SIZE + rows.size(), entries_at = names_at + names.size(), meta_at = entries_at + entries.size();
    std::string out;
    out.reserve(meta_at + meta.size());
    out.append("AVIX");
    put<uint32_t>(out, VERSION);
    out.append(commit);
    put<uint64_t>(out, nodes.size());
    put<uint64_t>(out, count_files);
    put<uint64_t>(out, total);
    uint64_t bits = 0;
    std::memcpy(&bits, &timestamp, sizeof bits);
    put<uint64_t>(out, bits);
    for (const uint64_t value : {names_at, names_len, entries_at, entries_len, meta_at, static_cast<uint64_t>(meta.size())}) {
        put<uint64_t>(out, value);
    }
    out.append(32, '\0');
    out += rows;
    out += names;
    out += entries;
    out.append(meta);
    return out;
}

Index::Index(const uint8_t* data, size_t size) : data_(data), size_(size) {
    if (size < HEADER_SIZE) damaged("shorter than a header");
    if (std::memcmp(data, "AVIX", 4) != 0 || get<uint32_t>(data + 4) != VERSION) damaged("not an index of this version");
    count_ = get<uint64_t>(data + 40);
    names_at_ = get<uint64_t>(data + 72);
    names_len_ = get<uint64_t>(data + 80);
    entries_at_ = get<uint64_t>(data + 88);
    entries_len_ = get<uint64_t>(data + 96);
    const uint64_t meta_at = get<uint64_t>(data + 104), meta_len = get<uint64_t>(data + 112);
    // Written as subtractions of values already known to be in range, so no sum can wrap.
    const bool ordered = names_at_ >= HEADER_SIZE && names_at_ <= size && count_ <= (names_at_ - HEADER_SIZE) / NODE_SIZE &&
                         entries_at_ >= names_at_ && entries_at_ <= size && names_len_ <= entries_at_ - names_at_ &&
                         meta_at >= entries_at_ && meta_at <= size && entries_len_ <= meta_at - entries_at_ &&
                         meta_len == size - meta_at;
    if (!count_ || !ordered) damaged("a section lies outside the file");
}

Row Index::row(uint64_t ino) const {
    if (ino < 1 || ino > count_) damaged("an inode is outside the node table");
    const uint8_t* at = data_ + HEADER_SIZE + (ino - 1) * NODE_SIZE;
    const Row found{get<uint32_t>(at), get<uint32_t>(at + 4), get<uint16_t>(at + 8), at[10], get<uint32_t>(at + 12),
                    get<uint32_t>(at + 16), get<uint64_t>(at + 24), get<uint64_t>(at + 32)};
    if (found.kind != DIR_KIND && found.kind != FILE_KIND) damaged("an inode is neither a file nor a folder");
    return found;
}

std::string_view Index::name(const Row& row) const {
    if (row.name_at > names_len_ || row.name_len > names_len_ - row.name_at) damaged("a name lies outside its section");
    return {reinterpret_cast<const char*>(data_) + names_at_ + row.name_at, row.name_len};
}

uint64_t Index::child(uint64_t parent, std::string_view wanted) const {
    const Row folder = row(parent);
    if (!(folder.children == 0 || (folder.first >= 1 && folder.first <= count_ && folder.children <= count_ - folder.first + 1))) {
        damaged("children lie outside the node table");
    }
    uint64_t low = folder.first, high = folder.first + static_cast<uint64_t>(folder.children);
    while (low < high) {  // the same search as `rules/mountindex.py`
        const uint64_t middle = low + (high - low) / 2;
        const std::string_view found = name(row(middle));
        if (found == wanted) return middle;
        if (found < wanted) low = middle + 1;
        else high = middle;
    }
    return 0;
}

Entry Index::entry(const Row& row) const {
    if (row.entry_at > entries_len_) damaged("an entry lies outside its section");
    uint64_t at = row.entry_at;
    const uint8_t* base = data_ + entries_at_;
    auto take = [&](uint64_t length) {
        if (length > entries_len_ - at) damaged("an entry lies outside its section");
        const uint8_t* out = base + at;
        at += length;
        return out;
    };
    auto digest = [&] { return std::string(reinterpret_cast<const char*>(take(32)), 32); };
    auto optional = [&]() -> std::optional<std::string> {
        if (*take(1) == 0) return std::nullopt;
        return digest();
    };
    auto text = [&] {
        const uint16_t length = get<uint16_t>(take(2));
        return std::string(reinterpret_cast<const char*>(take(length)), length);
    };
    Entry out;
    out.digest = digest();
    out.blocks = optional();
    out.type = text();
    out.kind = text();
    const uint32_t pieces = get<uint32_t>(take(4));
    for (uint32_t i = 0; i < pieces; ++i) {
        Piece piece;
        piece.digest = digest();
        piece.offset = get<uint64_t>(take(8));
        piece.size = get<uint64_t>(take(8));
        piece.name = text();
        piece.blocks = optional();
        out.pieces.push_back(std::move(piece));
    }
    return out;
}

}  // namespace avix
