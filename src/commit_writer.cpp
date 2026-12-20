#include "commit_writer.h"

#include "materialize.h"
#include "repo_files.h"
#include "sha256.h"

namespace av::commit {
namespace {

using pyjson::Json;
using pyjson::Style;

constexpr int kQueueWaitMs = 10000;

// load_pending_push: a queue that can't be read is never treated as empty.
Json load_queue(const repo::fs::path &path) {
    if (!repo::fs::exists(path)) return Json::array();
    std::optional<std::string> text = repo::read_file(path);
    if (!text) repo::fail("the push queue can't be read");
    Json queue = Json::parse(*text);
    if (!queue.is_array()) repo::fail("the push queue is damaged");
    return queue;
}

}  // namespace

void persist(const Request &r) {
    if (!files::is_object_id(r.hash)) repo::fail("bad commit id");
    if (r.ref.rfind("refs/heads/", 0) != 0 || !files::rel_path_problem(r.ref, false).empty()) repo::fail("bad ref");
    repo::fs::path root = repo::fs::u8path(r.root), av = root / ".av";
    std::string old = repo::read_stripped(av / repo::fs::u8path(r.ref));

    Json queue = Json::array();
    for (const auto &[ref_name, remote] : r.queue) queue.push_back({{"ref_name", ref_name}, {"remote", remote}});
    std::string record = "{\"commit\":" + r.compact + ",\"ref\":" + pyjson::dump(r.ref, Style::Compact) +
                         ",\"old\":" + pyjson::dump(old, Style::Compact) +
                         ",\"queue\":" + pyjson::dump(queue, Style::Compact);
    // The whole queue too: a power cut may leave the rewritten file empty.
    if (!r.queue.empty()) record += ",\"pending\":" + pyjson::dump(load_queue(av / "pending_push"), Style::Compact);
    record += "}";

    SHA256 sha;
    sha.update((const uint8_t *)record.data(), record.size());
    std::string digest = sha.hexdigest(), frame;
    for (int i = 0; i < 4; ++i) frame += (char)((record.size() >> (8 * i)) & 0xFF);
    for (int i = 0; i < 32; ++i) frame += (char)std::stoi(digest.substr((std::size_t)i * 2, 2), nullptr, 16);
    if (!repo::write_and_close(av / "journal", frame + record, true, true)) repo::fail("cannot write the journal");

    repo::write_atomically(av / "commits" / (r.hash + ".json"), repo::platform_text(r.pretty), false);
    for (const auto &[ref_name, remote] : r.queue) {
        repo::FileLock lock(av / "queue.lock", kQueueWaitMs);
        Json pending = load_queue(av / "pending_push");
        bool queued = false;
        for (const Json &e : pending)
            queued = queued || (e.value("commit_hash", std::string()) == r.hash &&
                                e.value("remote", std::string("origin")) == remote);
        if (queued) continue;
        Json entry = {{"commit_hash", r.hash}, {"ref_name", ref_name}};
        if (remote != "origin") entry["remote"] = remote;
        pending.push_back(entry);
        repo::write_atomically(av / "pending_push", pyjson::dump(pending, Style::Compact), false);
    }
    repo::write_ref(root, r.ref, r.hash, r.action, false);
}

}  // namespace av::commit
