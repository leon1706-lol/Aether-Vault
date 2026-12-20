#include "materialize.h"

#include <cstdio>
#include <filesystem>
#include <memory>
#include <random>
#include <stdexcept>

#include "sha256.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace fs = std::filesystem;

namespace av::files {
namespace {

constexpr std::size_t kMaxPathLength = 4096, kMaxComponent = 255, kMaxDepth = 64;

std::size_t code_points(const std::string &text) {
    std::size_t n = 0;
    for (unsigned char c : text) n += (c & 0xC0) != 0x80;
    return n;
}

bool reserved_name(const std::string &part) {
    std::string stem = part.substr(0, part.find('.'));
    for (char &c : stem) c = (char)((c >= 'A' && c <= 'Z') ? c + 32 : c);
    if (stem == "con" || stem == "prn" || stem == "aux" || stem == "nul") return true;
    return stem.size() == 4 && (stem.rfind("com", 0) == 0 || stem.rfind("lpt", 0) == 0) && stem[3] >= '0' &&
           stem[3] <= '9';
}

bool is_link(const fs::path &path, bool &exists, bool &directory) {
#ifdef _WIN32
    DWORD attributes = GetFileAttributesW(path.c_str());
    exists = attributes != INVALID_FILE_ATTRIBUTES;
    directory = exists && (attributes & FILE_ATTRIBUTE_DIRECTORY);
    return exists && (attributes & FILE_ATTRIBUTE_REPARSE_POINT);
#else
    std::error_code error;
    fs::file_status status = fs::symlink_status(path, error);
    exists = fs::exists(status);
    directory = fs::is_directory(status);
    return fs::is_symlink(status);
#endif
}

struct Closer {
    void operator()(std::FILE *f) const { std::fclose(f); }
};
using File = std::unique_ptr<std::FILE, Closer>;

File open_file(const fs::path &path, const char *mode) {
#ifdef _WIN32
    std::wstring wide(mode, mode + std::char_traits<char>::length(mode));
    return File(_wfopen(path.c_str(), wide.c_str()));
#else
    return File(std::fopen(path.c_str(), mode));
#endif
}

struct Temporary {
    fs::path path;
    ~Temporary() {
        std::error_code ignored;
        if (!path.empty()) fs::remove(path, ignored);
    }
};

}  // namespace

std::string rel_path_problem(const std::string &rel, bool windows) {
    if (rel.empty()) return "not a non-empty string";
    if (code_points(rel) > kMaxPathLength) return "too long";
    for (unsigned char c : rel)
        if (c < 0x20 || c == 0x7F) return "control or NUL character";
    if (rel.find('\\') != std::string::npos) return "backslash separator";
    bool drive = rel.size() >= 2 && rel[1] == ':' &&
                 ((rel[0] >= 'a' && rel[0] <= 'z') || (rel[0] >= 'A' && rel[0] <= 'Z'));
    if (rel[0] == '/' || drive) return "absolute or drive-qualified";
    std::vector<std::string> parts;
    for (std::size_t from = 0;;) {
        std::size_t slash = rel.find('/', from);
        parts.push_back(rel.substr(from, slash - from));
        if (slash == std::string::npos) break;
        from = slash + 1;
    }
    if (parts.size() > kMaxDepth) return "too deep";
    for (const std::string &part : parts) {
        if (part.empty() || part == "." || part == "..") return "empty, '.' or '..' component";
        if (part.size() > kMaxComponent) return "component too long";
        if (windows && (part.find_first_of("<>:\"|?*") != std::string::npos || part.back() == ' ' ||
                        part.back() == '.' || reserved_name(part)))
            return "not a valid Windows file name";
    }
    std::string first = parts[0];
    for (char &c : first) c = (char)((c >= 'A' && c <= 'Z') ? c + 32 : c);
    if (first == ".av") return "inside the repository's own .av directory";
    return "";
}

bool is_object_id(const std::string &hash) {
    return hash.size() == 64 && hash.find_first_not_of("0123456789abcdef") == std::string::npos;
}

void assemble(const std::string &objects_dir, const std::string &repo_root, const std::string &rel,
              const std::string &file_hash, const std::vector<Piece> &pieces) {
#ifdef _WIN32
    const bool windows = true;
#else
    const bool windows = false;
#endif
    std::string problem = rel_path_problem(rel, windows);
    if (!problem.empty()) throw std::runtime_error("unsafe path: " + problem);
    if (!is_object_id(file_hash)) throw std::runtime_error("bad object id");
    fs::path current = fs::u8path(repo_root), relative = fs::u8path(rel);
    std::vector<fs::path> parts(relative.begin(), relative.end());
    for (std::size_t i = 0; i + 1 < parts.size(); ++i) {
        current /= parts[i];
        bool exists = false, directory = false;
        if (is_link(current, exists, directory)) throw std::runtime_error("a link is on the way");
        if (!exists)
            fs::create_directory(current);
        else if (!directory)
            throw std::runtime_error("a file is in the way of a directory");
    }
    fs::path destination = current / parts.back();
    bool exists = false, directory = false;
    if (is_link(destination, exists, directory)) throw std::runtime_error("the target is a link");
    if (directory) throw std::runtime_error("a directory is in the way");

    std::random_device random;
    char suffix[24];
    std::snprintf(suffix, sizeof suffix, ".av-restore-%08x", (unsigned)random());
    Temporary temporary{current / suffix};
    File out = open_file(temporary.path, "wbx");
    if (!out) throw std::runtime_error("cannot create a temporary file");

    std::vector<Piece> all = pieces;
    if (all.empty()) all.push_back(Piece{file_hash});
    SHA256 whole;
    long long written = 0;
    std::vector<unsigned char> buffer(1 << 20);
    for (const Piece &piece : all) {
        if (!is_object_id(piece.hash)) throw std::runtime_error("bad object id");
        File in = open_file(fs::u8path(objects_dir) / piece.hash.substr(0, 2) / piece.hash.substr(2), "rb");
        if (!in) throw std::runtime_error("missing object " + piece.hash);
        SHA256 one;
        long long size = 0;
        for (std::size_t n; (n = std::fread(buffer.data(), 1, buffer.size(), in.get())) > 0;) {
            one.update(buffer.data(), n);
            whole.update(buffer.data(), n);
            if (std::fwrite(buffer.data(), 1, n, out.get()) != n) throw std::runtime_error("write failed");
            size += (long long)n;
        }
        if (std::ferror(in.get())) throw std::runtime_error("read failed");
        if (one.hexdigest() != piece.hash || (piece.size >= 0 && piece.size != size) ||
            (piece.offset >= 0 && piece.offset != written))
            throw std::runtime_error("object " + piece.hash + " does not match");
        written += size;
    }
    if (whole.hexdigest() != file_hash) throw std::runtime_error("the file does not match its hash");
    if (std::fflush(out.get()) != 0) throw std::runtime_error("write failed");
    out.reset();
    fs::rename(temporary.path, destination);  // atomic, replaces an existing file
    temporary.path.clear();
}

}  // namespace av::files
