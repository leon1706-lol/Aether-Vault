// The persist step of a commit, shared by `_finalize_commit()` (through aether_core) and the native launcher: one
// fsynced journal record, then the commit file, the push queue, the ref and the reflog without their own fsync
// (journal.py replays them after a crash).
#pragma once

#include <string>
#include <utility>
#include <vector>

namespace av::commit {

struct Request {
    std::string root;         // repository root, UTF-8
    std::string hash;         // 64 hex digits
    std::string compact;      // the commit, json.dumps(separators=(",", ":"))
    std::string pretty;       // the commit, json.dumps(indent=2)
    std::string ref;          // "refs/heads/<branch>"
    std::string action;       // the reflog text
    std::vector<std::pair<std::string, std::string>> queue;  // (ref name, remote name)
};

// The caller holds the repository lock. Throws std::runtime_error; nothing is written unless the record is.
void persist(const Request &request);

}  // namespace av::commit
