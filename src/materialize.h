// Writes one tracked file from the object store into the working tree: path rules, no links on the way, every
// piece and the whole file verified in a temporary file before it replaces anything. The single restore path's
// core, shared by `_materialize_tree()` (through aether_core) and the native launcher.
#pragma once

#include <string>
#include <vector>

namespace av::files {

struct Piece {
    std::string hash;
    long long size = -1;    // -1: not recorded
    long long offset = -1;  // -1: not recorded
};

// Why `rel` (UTF-8) may not be a repository path, or "" when it may. The rules of av_server/relpath.py.
std::string rel_path_problem(const std::string &rel, bool windows);

bool is_object_id(const std::string &hash);  // 64 lower-case hex digits

// `repo_root` and `objects_dir` are UTF-8. Without pieces the whole object `file_hash` is copied. Throws
// std::runtime_error and leaves the destination untouched when anything is missing, unsafe or wrong.
void assemble(const std::string &objects_dir, const std::string &repo_root, const std::string &rel,
              const std::string &file_hash, const std::vector<Piece> &pieces);

}  // namespace av::files
