// The mount index of one commit (`AVIX` 1), the same format as `av_driver/fs/mountindex.py` reads and writes.
// Every offset is checked against its section before it is used; anything off throws std::invalid_argument.
#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace avix {

constexpr size_t HEADER_SIZE = 152;
constexpr size_t NODE_SIZE = 40;
constexpr uint32_t VERSION = 1;
constexpr uint8_t DIR_KIND = 0, FILE_KIND = 1;

struct Piece {
    std::string digest;  // 32 raw bytes
    uint64_t offset = 0, size = 0;
    std::string name;
    std::optional<std::string> blocks;
};

struct Entry {
    std::string digest;
    std::optional<std::string> blocks;
    std::string type, kind;
    std::vector<Piece> pieces;
};

struct File {
    std::string path;  // UTF-8, '/' separated
    uint64_t size = 0;
    Entry entry;
};

struct Row {
    uint32_t parent, name_at;
    uint16_t name_len;
    uint8_t kind;
    uint32_t children, first;
    uint64_t size, entry_at;
};

// The index of `files` (sorted by path, byte order). The payload digest in the header is left zero for the caller to fill.
std::string build(std::string_view commit, double timestamp, const std::vector<File>& files, std::string_view meta);

// A view of an index the caller keeps in memory. Nothing is copied.
class Index {
public:
    Index(const uint8_t* data, size_t size);

    uint64_t count() const { return count_; }
    Row row(uint64_t ino) const;
    std::string_view name(const Row& row) const;
    uint64_t child(uint64_t parent, std::string_view name) const;  // 0: no such name
    Entry entry(const Row& row) const;

private:
    const uint8_t* data_;
    size_t size_;
    uint64_t count_, names_at_, names_len_, entries_at_, entries_len_;
};

}  // namespace avix
