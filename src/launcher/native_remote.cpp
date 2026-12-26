// The rule of this file: whatever is not the ordinary successful case throws Fallback, and the launcher runs Python.
// Everything received is verified against its hash before it is stored, and a command checks all it can before it
// changes the repository.
#include "native_remote.h"

#include "ignore_rules.h"

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <random>
#include <regex>
#include <set>
#include <thread>
#include <chrono>
#include <cmath>

#include "../inflate.h"
#include "../materialize.h"
#include "../net_fetch.h"
#include "../net_http.h"
#include "../py_json.h"
#include "../repo_files.h"
#include "../commit_writer.h"
#include "../sha256.h"

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;

namespace av::remote {
namespace {

using Json = pyjson::Json;
using pyjson::Style;

struct Fallback : std::runtime_error {
    using std::runtime_error::runtime_error;
};

[[noreturn]] void fall_back(const std::string &why) { throw Fallback(why); }

std::string env(const char *name) {
#ifdef _WIN32
    std::wstring wide(name, name + std::char_traits<char>::length(name));
    const wchar_t *value = _wgetenv(wide.c_str());
    if (!value) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, value, -1, nullptr, 0, nullptr, nullptr);
    std::string out((std::size_t)n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, value, -1, &out[0], n, nullptr, nullptr);
    out.resize((std::size_t)n - 1);
    return out;
#else
    const char *value = std::getenv(name);
    return value ? value : "";
#endif
}

std::string utf8(const fs::path &path) { return path.u8string(); }

using repo::append_reflog;
using repo::platform_text;
using repo::random_hex;
using repo::read_file;
using repo::read_stripped;
using repo::strip;
using repo::write_atomically;

struct FileStamp {
    bool exists = false;
    bool regular = false;
    long long size = 0, mtime_ns = 0;
};

// The values Python's os.stat reports as st_size and st_mtime_ns.
FileStamp stamp(const fs::path &path) {
    FileStamp s;
#ifdef _WIN32
    WIN32_FILE_ATTRIBUTE_DATA data;
    if (!GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data)) return s;
    s.exists = true;
    s.regular = !(data.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
    s.size = ((long long)data.nFileSizeHigh << 32) | data.nFileSizeLow;
    long long ticks = ((long long)data.ftLastWriteTime.dwHighDateTime << 32) | data.ftLastWriteTime.dwLowDateTime;
    s.mtime_ns = (ticks - 116444736000000000LL) * 100;
#else
    struct ::stat st;
    if (::stat(path.c_str(), &st) != 0) return s;
    s.exists = true;
    s.regular = S_ISREG(st.st_mode);
    s.size = (long long)st.st_size;
#ifdef __APPLE__
    s.mtime_ns = (long long)st.st_mtimespec.tv_sec * 1000000000LL + st.st_mtimespec.tv_nsec;
#else
    s.mtime_ns = (long long)st.st_mtim.tv_sec * 1000000000LL + st.st_mtim.tv_nsec;
#endif
#endif
    return s;
}

// -- the registry ------------------------------------------------------------------------------------------------

std::string query_value(const std::string &text) {
    static const char *hex = "0123456789ABCDEF";
    std::string out;
    for (unsigned char c : text) {
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_' ||
            c == '.' || c == '~')
            out += (char)c;
        else
            out += std::string("%") + hex[c >> 4] + hex[c & 15];
    }
    return out;
}

// What a registry sends is untrusted: nesting deep enough to overflow the stack on a later copy is refused.
Json parse_untrusted(const std::string &text) {
    return Json::parse(text, [](int depth, Json::parse_event_t, Json &) {
        if (depth > 100) fall_back("JSON nested too deeply");
        return true;
    });
}

struct Registry {
    net::Url url;
    net::Headers headers;
    int timeout = 30;
    std::unique_ptr<net::Client> client;

    Registry(const std::string &address, const std::string &token, bool allow_insecure) {
        url = net::parse_url(address);
        if (!token.empty()) {
            if (!allow_insecure && !net::may_send_credentials(url)) fall_back("no token over plain http");
            headers["Authorization"] = "Bearer " + token;
        }
        std::string configured = env("AV_HTTP_TIMEOUT");
        if (!configured.empty()) timeout = std::max(1, std::atoi(configured.c_str()));
        client = std::make_unique<net::Client>(url, headers, timeout);
        if (client->request("GET", "/api/health").status != 200) fall_back("the registry is not healthy");
    }

    Json get(const std::string &path) {
        net::Response response = client->request("GET", path);
        if (response.status != 200) fall_back("GET " + path + " answered " + std::to_string(response.status));
        return parse_untrusted(response.body);
    }
};

void download(const Registry &registry, const fs::path &repo, const std::vector<std::string> &hashes,
              const std::set<std::string> &tiny = {}) {
    net::download_objects(registry.url, registry.headers, registry.timeout, utf8(repo / ".av" / "objects"), hashes,
                          tiny);
}

bool have_object(const fs::path &repo, const std::string &hash) {
    if (!files::is_object_id(hash)) fall_back("bad object id");
    return fs::exists(repo / ".av" / "objects" / hash.substr(0, 2) / hash.substr(2));
}

// Tags the registry has and this repository lacks would have to be written: Python does that.
void require_no_new_tags(Registry &registry, const fs::path &repo, const std::string &project) {
    Json refs = registry.get("/api/refs?project_id=" + query_value(project) + "&kind=tag&limit=5000");
    std::string prefix = project + "/tags/";
    for (auto it = refs.begin(); it != refs.end(); ++it) {
        if (it.key().rfind(prefix, 0) != 0 || !it.value().is_string()) continue;
        std::string name = it.key().substr(prefix.size());
        if (!files::rel_path_problem(name, true).empty() || !fs::exists(repo / ".av" / "tags" / fs::u8path(name)))
            fall_back("the registry has a tag to receive");
    }
}

// A commit row's exact hashed bytes, verified, as the object `.av/commits/<hash>.json` holds.
Json verified_commit(const Json &row) {
    std::string hash = row.at("hash").get<std::string>();
    if (!files::is_object_id(hash) || !row.contains("payload") || !row["payload"].is_string())
        fall_back("a commit without its hashed bytes");
    static const std::string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string packed;
    unsigned buffer = 0;
    int bits = 0;
    for (char c : row["payload"].get_ref<const std::string &>()) {
        if (c == '=') break;
        std::size_t value = alphabet.find(c);
        if (value == std::string::npos) fall_back("bad payload encoding");
        buffer = (buffer << 6) | (unsigned)value;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            packed += (char)((buffer >> bits) & 0xFF);
        }
    }
    std::string data = inflate::zlib_inflate(packed, 256u * 1024 * 1024);
    if (SHA256::hash_bytes(data) != hash) fall_back("a commit does not match its hash");
    Json commit = parse_untrusted(data);
    if (!commit.is_object()) fall_back("a commit is not an object");
    commit["hash"] = hash;
    if (row.contains("signature") && !row["signature"].is_null() && !row["signature"].empty())
        commit["signature"] = row["signature"];
    if (!commit.contains("parents")) commit["parents"] = Json::array();
    if (!commit.contains("tags")) commit["tags"] = Json::array();
    if (!commit.contains("metrics")) commit["metrics"] = Json::object();
    return commit;
}

void write_commit(const fs::path &repo, const Json &commit, bool durable) {
    write_atomically(repo / ".av" / "commits" / (commit["hash"].get<std::string>() + ".json"),
                     platform_text(pyjson::dump(commit, Style::Indent2)), durable);
}

struct Entry {
    std::string hash, type = "file";
    long long size = 0;
    Json layers = Json::array(), chunks = Json::array();
    std::string blocks;  // the checksum list of the whole file, when it has one
    std::vector<files::Piece> pieces;  // in file order
};

// A commit's flat tree with every path and id checked.
std::map<std::string, Entry> read_tree(const Json &commit) {
    const Json tree = commit.value("tree", Json::object());
    if (!tree.is_object() || tree.contains("code") || tree.contains("artifacts")) fall_back("an old tree format");
#ifdef _WIN32
    const bool windows = true;
#else
    const bool windows = false;
#endif
    std::map<std::string, Entry> entries;
    for (auto it = tree.begin(); it != tree.end(); ++it) {
        if (!files::rel_path_problem(it.key(), windows).empty()) fall_back("an unsafe path in the tree");
        const Json &info = it.value();
        Entry e;
        e.hash = info.at("hash").get<std::string>();
        e.size = info.value("size", 0LL);
        e.type = info.value("type", std::string("file"));
        e.layers = info.value("layers", Json::array());
        e.chunks = info.value("chunks", Json::array());
        if (info.contains("blocks") && info["blocks"].is_string()) e.blocks = info["blocks"].get<std::string>();
        std::vector<Json> parts;
        for (const Json &p : e.layers.empty() ? e.chunks : e.layers) parts.push_back(p);
        if (e.layers.empty())
            std::stable_sort(parts.begin(), parts.end(), [](const Json &a, const Json &b) {
                return a.value("offset", 0LL) < b.value("offset", 0LL);
            });
        for (const Json &p : parts)
            e.pieces.push_back({p.at("hash").get<std::string>(), p.value("size", -1LL), p.value("offset", -1LL)});
        entries[it.key()] = std::move(e);
    }
    return entries;
}

std::vector<std::string> missing_objects(const fs::path &repo, const std::map<std::string, Entry> &tree) {
    std::vector<std::string> missing;
    std::set<std::string> seen;
    for (const auto &[path, entry] : tree) {
        std::vector<std::string> hashes;
        for (const files::Piece &p : entry.pieces) hashes.push_back(p.hash);
        if (hashes.empty()) hashes.push_back(entry.hash);
        for (const std::string &hash : hashes)
            if (seen.insert(hash).second && !have_object(repo, hash)) missing.push_back(hash);
    }
    return missing;
}

// Objects of the tree that are small enough for the batch request.
std::set<std::string> tiny_objects(const std::map<std::string, Entry> &tree) {
    std::set<std::string> tiny;
    for (const auto &[path, entry] : tree) {
        for (const files::Piece &p : entry.pieces)
            if (p.size > 0 && p.size <= 1024 * 1024) tiny.insert(p.hash);
        if (entry.pieces.empty() && entry.size > 0 && entry.size <= 1024 * 1024) tiny.insert(entry.hash);
    }
    return tiny;
}

// Writes every file of the tree and returns the index entries with the values now on disk.
Json materialize(const fs::path &repo, const std::map<std::string, Entry> &tree) {
    Json entries = Json::object();
    for (const auto &[path, e] : tree) {
        files::assemble(utf8(repo / ".av" / "objects"), utf8(repo), path, e.hash, e.pieces);
        FileStamp s = stamp(repo / fs::u8path(path));
        Json entry = {{"hash", e.hash}, {"size", s.size}, {"mtime_ns", s.mtime_ns}, {"type", e.type},
                      {"staged", false},
                      {"pointer", e.type == "artifact" ? Json(path + ".av-pointer") : Json(nullptr)}};
        if (!e.layers.empty()) entry["layers"] = e.layers;
        if (!e.chunks.empty()) entry["chunks"] = e.chunks;
        if (!e.blocks.empty()) entry["blocks"] = e.blocks;
        entries[path] = std::move(entry);
    }
    return entries;
}

void write_index(const fs::path &repo, const Json &entries) {
    write_atomically(repo / ".av" / "index", pyjson::dump(Json{{"entries", entries}}, Style::Compact), true);
}

// -- what every command needs ------------------------------------------------------------------------------------

struct Args {
    bool json = false;
    std::string command;
    std::vector<std::string> rest;
};

// Stored accounts, their PIN lock and SSO sessions are resolved by Python.
void require_no_stored_credentials() {
    std::string home = env("USERPROFILE");
#ifndef _WIN32
    home = env("HOME");
#endif
    if (home.empty()) fall_back("no home directory");
    for (const char *name : {"accounts.json", "session.json"})
        if (fs::exists(fs::u8path(home) / ".aether-vault" / name)) fall_back(std::string(name) + " exists");
}

void require_plain_environment() {
    for (const char *name : {"AV_NO_NATIVE_NET", "AV_COMPRESS", "AV_ACCESS_TOKEN", "HTTP_PROXY", "HTTPS_PROXY",
                             "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"})
        if (!env(name).empty()) fall_back(std::string(name) + " is set");
    require_no_stored_credentials();
}

fs::path find_root() {
    fs::path current = fs::current_path();
    while (!fs::is_directory(current / ".av")) {
        if (current == current.parent_path()) fall_back("not a repository");
        current = current.parent_path();
    }
    return current;
}

struct Repository {
    fs::path root;
    Json config;
    std::string project, url, token;
    bool allow_insecure = false;
};

Repository open_repository(bool journal_allowed = false) {
    Repository repo;
    fs::path current = find_root();
    repo.root = current;
    std::optional<std::string> text = read_file(current / ".av" / "config");
    if (!text) fall_back("no config");
    repo.config = Json::parse(*text);
    const Json &c = repo.config;
    if (c.value("format", 1) != 1 || c.contains("min_client")) fall_back("a newer repository format");
    if (c.value("compress", std::string("off")) != "off") fall_back("compression is on");
    if (c.contains("account")) fall_back("bound to an account");
    repo.project = c.value("project_id", std::string());
    repo.url = c.value("remote_url", std::string());
    repo.token = c.value("remote_api_token", std::string());
    repo.allow_insecure = c.value("allow_insecure_auth", false);
    if (repo.project.empty() || repo.url.empty()) fall_back("no remote or no project id");
    std::error_code ignored;
    if (!journal_allowed && fs::file_size(current / ".av" / "journal", ignored) > 0 && !ignored)
        fall_back("the journal holds commits");
    return repo;
}

std::string head_branch(const fs::path &repo) {
    std::string head = strip(read_file(repo / ".av" / "HEAD").value_or(""));
    if (head.rfind("ref: refs/heads/", 0) != 0) fall_back("HEAD is detached");
    return head.substr(16);
}

Outcome answer(const Args &args, const std::string &version, const Json &data, const std::string &text) {
    if (!args.json) return {0, text};
    Json envelope = {{"ok", true}, {"data", data}, {"error", nullptr},
                     {"meta", {{"command", args.command}, {"version", version}}}};
    return {0, pyjson::dump(envelope, Style::Spaced) + "\n"};
}

std::string grouped(long long value) {
    std::string digits = std::to_string(value);
    for (int at = (int)digits.size() - 3; at > 0; at -= 3) digits.insert((std::size_t)at, ",");
    return digits;
}

// -- fetch -------------------------------------------------------------------------------------------------------

Outcome fetch(const Args &args, const std::string &version) {
    bool all = false;
    std::vector<std::string> paths;
    for (const std::string &a : args.rest) {
        if (a == "--all")
            all = true;
        else if (a.empty() || a[0] == '-')
            fall_back("an option");
        else
            paths.push_back(a);
    }
    if (!all && paths.empty()) fall_back("no paths");
    Repository repo = open_repository();

    std::string head = strip(read_file(repo.root / ".av" / "HEAD").value_or(""));
    std::string tip = head.rfind("ref: ", 0) == 0
                          ? strip(read_file(repo.root / ".av" / fs::u8path(head.substr(5))).value_or(""))
                          : head;
    if (!files::is_object_id(tip)) fall_back("no commit yet");
    std::optional<std::string> text = read_file(repo.root / ".av" / "commits" / (tip + ".json"));
    if (!text) fall_back("the commit file is missing");
    std::map<std::string, Entry> tree = read_tree(Json::parse(*text));

    std::vector<std::string> selected;
    fs::path root = fs::canonical(repo.root), cwd = fs::canonical(fs::current_path());
    for (const std::string &p : paths) {
        std::string rel = (cwd / fs::u8path(p)).lexically_normal().lexically_relative(root).generic_u8string();
        if (!tree.count(rel)) fall_back("not a tracked path");
        selected.push_back(rel);
    }
    if (all) {
        selected.clear();
        for (const auto &item : tree) selected.push_back(item.first);
    }

    struct Wanted {
        std::string path, hash;
        long long size;
    };
    std::vector<Wanted> wanted;
    long long already = 0;
    for (const std::string &rel : selected) {
        const Entry &e = tree.at(rel);
        std::vector<std::pair<std::string, long long>> parts;
        for (const Json &p : e.layers) parts.emplace_back(p.at("hash").get<std::string>(), p.value("size", 0LL));
        for (const Json &p : e.chunks) parts.emplace_back(p.at("hash").get<std::string>(), p.value("size", 0LL));
        if (parts.empty()) parts.emplace_back(e.hash, e.size);
        for (const auto &[hash, size] : parts) {
            if (have_object(repo.root, hash))
                ++already;
            else
                wanted.push_back({rel, hash, size});
        }
    }

    Registry registry(repo.url, repo.token, repo.allow_insecure);
    require_no_new_tags(registry, repo.root, repo.project);
    std::vector<std::string> hashes;
    std::set<std::string> seen;
    for (const Wanted &w : wanted)
        if (seen.insert(w.hash).second) hashes.push_back(w.hash);
    std::set<std::string> batchable;
    for (const Wanted &w : wanted)
        if (w.size > 0 && w.size <= 1024 * 1024) batchable.insert(w.hash);
    download(registry, repo.root, hashes, batchable);

    // Python reports the objects of the batch request first when there are enough small ones for it.
    if (batchable.size() >= 16)
        std::stable_partition(wanted.begin(), wanted.end(), [&](const Wanted &w) { return batchable.count(w.hash) > 0; });
    Json fetched = Json::array();
    long long bytes = 0;
    for (const Wanted &w : wanted) {
        fetched.push_back({{"path", w.path}, {"hash", w.hash}, {"bytes", w.size}});
        bytes += w.size;
    }
    Json data = {{"fetched", fetched}, {"already_local", already}, {"bytes", bytes},
                 {"tags_received", Json::array()}};
    std::string line = fetched.empty()
                           ? "Nothing to fetch \xE2\x80\x94 " + std::to_string(already) + " object(s) already local.\n"
                           : "Fetched " + std::to_string(fetched.size()) + " object(s), " + grouped(bytes) + " bytes (" +
                                 std::to_string(already) + " already local).\n";
    return answer(args, version, data, line);
}

// -- clone -------------------------------------------------------------------------------------------------------

struct Staging {
    fs::path path;
    ~Staging() {
        std::error_code ignored;
        if (!path.empty()) fs::remove_all(path, ignored);
    }
};

Json find_project(const Json &projects, const std::string &wanted) {
    for (const Json &p : projects)
        if (p.value("project_id", std::string()) == wanted) return p;
    std::vector<Json> exact, prefix;
    for (const Json &p : projects) {
        std::string name = p.value("project_name", std::string());
        if (name == wanted) exact.push_back(p);
        if (name.rfind(wanted, 0) == 0) prefix.push_back(p);
    }
    if (exact.size() == 1) return exact[0];
    if (exact.empty() && prefix.size() == 1) return prefix[0];
    fall_back("no single project of that name");
}

Outcome clone(const Args &args, const std::string &version) {
    std::vector<std::string> positional;
    std::string url, token;
    for (std::size_t i = 0; i < args.rest.size(); ++i) {
        const std::string &a = args.rest[i];
        if ((a == "--remote-url" || a == "--token") && i + 1 < args.rest.size())
            (a == "--token" ? token : url) = args.rest[++i];
        else if (a.empty() || a[0] == '-')
            fall_back("an option");
        else
            positional.push_back(a);
    }
    if (positional.empty() || positional.size() > 2) fall_back("unexpected arguments");
    if (url.empty()) url = env("AV_REMOTE_URL");
    if (url.empty()) url = "http://localhost:8000";
    if (token.empty()) token = env("AV_API_TOKEN");

    fs::path target = positional.size() == 2 ? fs::u8path(positional[1]) : fs::u8path(positional[0]);
    target = fs::weakly_canonical(fs::absolute(target)).lexically_normal();
    if (!target.has_filename()) target = target.parent_path();
    if (fs::exists(target) && !(fs::is_directory(target) && fs::is_empty(target))) fall_back("the target is not empty");

    Registry registry(url, token, false);
    const Json project = find_project(registry.get("/api/projects").at("projects"), positional[0]);
    std::string pid = project.at("project_id").get<std::string>();
    std::string name = project.value("project_name", std::string());
    if (name.empty()) name = utf8(target.filename());
    Json refs = registry.get("/api/refs?limit=5000&offset=0&project_id=" + query_value(pid));
    if (refs.size() >= 5000) fall_back("too many refs for one page");
    std::string branch;
    for (const char *candidate : {"main", "master"})
        if (branch.empty() && refs.contains(pid + "/" + candidate)) branch = candidate;
    if (branch.empty()) fall_back("no main or master branch");
    std::string tip = refs.at(pid + "/" + branch).get<std::string>();

    // Build beside the target and rename at the end: a failure leaves no half-made repository.
    Staging staging{target};
    staging.path += ".av-clone-" + random_hex(4);
    fs::path root = staging.path;
    for (const char *dir : {"objects", "commits"}) fs::create_directories(root / ".av" / dir);
    fs::create_directories(root / ".av" / "refs" / "heads");
    require_no_new_tags(registry, root, pid);

    Json tip_commit;
    long long count = 0;
    std::string page = "0";
    while (true) {
        Json answer_page = registry.get("/api/commits?project_id=" + query_value(pid) + "&limit=500&offset=" + page +
                                        "&include_layers=true");
        const Json &rows = answer_page.at("commits");
        for (const Json &row : rows) {
            Json commit = verified_commit(row);
            if (commit["hash"] == tip) tip_commit = commit;
            write_commit(root, commit, false);
            ++count;
        }
        if (rows.empty() || !answer_page.contains("next_offset") || answer_page["next_offset"].is_null()) break;
        page = std::to_string(answer_page["next_offset"].get<long long>());
    }
    if (tip_commit.is_null()) fall_back("the branch tip is not in the history");

    std::map<std::string, Entry> tree = read_tree(tip_commit);
    std::vector<std::string> missing = missing_objects(root, tree);
    download(registry, root, missing, tiny_objects(tree));

    Json config = {{"format", 1}, {"lfs_threshold_mb", 50}, {"remote_url", url}, {"project_id", pid},  // GCOVR_EXCL_LINE unwinding code
                   {"project_name", name}, {"login_mode", "local"}};
    if (!token.empty()) config["remote_api_token"] = token;
    write_atomically(root / ".av" / "config", platform_text(pyjson::dump(config, Style::Indent2)), true, true);
    write_atomically(root / ".av" / "HEAD", platform_text("ref: refs/heads/main\n"), true);
    if (branch != "main") write_atomically(root / ".av" / "HEAD", platform_text("ref: refs/heads/" + branch + "\n"), true);
    repo::write_ref(root, "refs/heads/" + branch, tip, "clone: " + tip.substr(0, 7), true);
    write_index(root, materialize(root, tree));

    if (fs::exists(target)) fs::remove(target);  // the empty directory the caller named
    fs::rename(root, target);
    staging.path.clear();

    Json data = {{"project_id", pid},
                 {"project_name", project.contains("project_name") ? project["project_name"] : Json(nullptr)},
                 {"directory", utf8(target)}, {"branch", branch}, {"tip", tip}, {"commits", count},
                 {"downloaded_objects", missing.size()}, {"tags_received", Json::array()}};
    std::string shown = project.contains("project_name") && project["project_name"].is_string()
                            ? project["project_name"].get<std::string>()
                            : "None";
    std::string text = "Cloned '" + shown + "' (" + std::to_string(count) + " commit(s)) into " + utf8(target) +
                       "\n  branch " + branch + " @ [" + tip.substr(0, 7) + "]";
    if (!missing.empty()) text += " \xE2\x80\x94 downloaded " + std::to_string(missing.size()) + " object(s)";
    return answer(args, version, data, text + "\n");
}

// -- pull --------------------------------------------------------------------------------------------------------

Outcome pull(const Args &args, const std::string &version) {
    if (!args.rest.empty()) fall_back("an option");
    Repository repo = open_repository();
    std::string branch = head_branch(repo.root);
    std::string ref = "refs/heads/" + branch;
    std::string local = strip(read_file(repo.root / ".av" / fs::u8path(ref)).value_or(""));
    if (!files::is_object_id(local)) fall_back("no local commit");

    Registry registry(repo.url, repo.token, repo.allow_insecure);
    // Python puts the name into the path as it is; only names that need no escaping are handled here.
    if ((repo.project + branch).find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-/") !=
        std::string::npos)
        fall_back("a branch name that needs escaping");
    net::Response answer_ref = registry.client->request("GET", "/api/refs/" + repo.project + "/" + branch);
    if (answer_ref.status != 200) fall_back("no remote branch");
    std::string tip = parse_untrusted(answer_ref.body).value("commit_hash", std::string());
    if (!files::is_object_id(tip)) fall_back("no remote tip");
    require_no_new_tags(registry, repo.root, repo.project);
    if (tip == local)
        return answer(args, version,
                      {{"pulled", false}, {"reason", "up_to_date"}, {"tip", local}, {"tags_received", Json::array()}},
                      "Already up to date.\n");

    // Only the plain fast-forward: a straight first-parent line from the remote tip down to the local one.
    std::map<std::string, Json> known;
    std::string page = "0";
    bool exhausted = false;
    std::vector<Json> fetched;
    for (std::string cursor = tip; cursor != local;) {
        while (!known.count(cursor) && !exhausted) {
            Json answer_page = registry.get("/api/commits?project_id=" + query_value(repo.project) +
                                            "&limit=500&offset=" + page + "&include_layers=true");
            const Json &rows = answer_page.at("commits");
            for (const Json &row : rows) known[row.at("hash").get<std::string>()] = row;
            if (rows.empty() || !answer_page.contains("next_offset") || answer_page["next_offset"].is_null())
                exhausted = true;
            else
                page = std::to_string(answer_page["next_offset"].get<long long>());
        }
        if (!known.count(cursor) || fs::exists(repo.root / ".av" / "commits" / (cursor + ".json")) ||
            fetched.size() > 100000)
            fall_back("not a plain fast-forward");
        fetched.push_back(verified_commit(known[cursor]));
        const Json &parents = fetched.back()["parents"];
        if (!parents.is_array() || parents.size() != 1) fall_back("a merge or a root commit on the way");
        cursor = parents[0].get<std::string>();
    }

    std::map<std::string, Entry> tree = read_tree(fetched.front());
    repo::FileLock lock(repo.root / ".av" / "lock", 0);
    if (strip(read_file(repo.root / ".av" / fs::u8path(ref)).value_or("")) != local) fall_back("the branch moved");
    std::optional<std::string> index_text = read_file(repo.root / ".av" / "index");
    if (!index_text) fall_back("no index");
    Json index = Json::parse(*index_text);
    if (index.contains("removed")) fall_back("a removal is staged");
    const Json &old_entries = index.at("entries");
    // Obviously clean only: every tracked file unchanged by size and time, nothing staged, nothing in the way.
    for (auto it = old_entries.begin(); it != old_entries.end(); ++it) {
        if (!files::rel_path_problem(it.key(), false).empty()) fall_back("an unsafe path in the index");
        FileStamp s = stamp(repo.root / fs::u8path(it.key()));
        if (!s.regular || it.value().value("staged", true) || s.size != it.value().value("size", -1LL) ||
            s.mtime_ns != it.value().value("mtime_ns", -1LL))
            fall_back("the working tree has changes");
    }
    for (const auto &item : tree) {
        if (!old_entries.contains(item.first) && fs::exists(fs::symlink_status(repo.root / fs::u8path(item.first))))
            fall_back("an untracked file is in the way");
        for (std::size_t cut = item.first.find('/'); cut != std::string::npos; cut = item.first.find('/', cut + 1))
            if (fs::is_regular_file(repo.root / fs::u8path(item.first.substr(0, cut))))
                fall_back("a file is where a folder belongs");
    }
    for (auto it = old_entries.begin(); it != old_entries.end(); ++it)
        if (!tree.count(it.key())) fall_back("a file was deleted on the registry");

    download(registry, repo.root, missing_objects(repo.root, tree), tiny_objects(tree));
    for (const Json &commit : fetched) write_commit(repo.root, commit, true);
    write_index(repo.root, materialize(repo.root, tree));
    repo::write_ref(repo.root, ref, tip, "pull: fast-forward", true);

    Json data = {{"pulled", true}, {"branch", branch}, {"from", local}, {"to", tip},
                 {"new_commits", fetched.size()}, {"tags_received", Json::array()}};
    std::string text = "Fast-forwarded " + branch + ": " + local.substr(0, 7) + " \xE2\x86\x92 " + tip.substr(0, 7) +
                       " (" + std::to_string(fetched.size()) + " new commit(s))\n";
    return answer(args, version, data, text);
}

// `click.secho`: coloured on a terminal only.
std::string coloured(const std::string &line, const char *code) {
#ifdef _WIN32
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    DWORD mode = 0;
    if (!GetConsoleMode(out, &mode) || !SetConsoleMode(out, mode | ENABLE_VIRTUAL_TERMINAL_PROCESSING))
        return line + "\n";
#else
    if (!::isatty(STDOUT_FILENO)) return line + "\n";
#endif
    return std::string("\x1b[") + code + "m" + line + "\x1b[0m\n";
}

std::string repr(const Json &value) {
    return value.is_number_float() ? pyjson::float_repr(value.get<double>()) : std::to_string(value.get<long long>());
}

Outcome answer_commit(const Args &args, const std::string &version, const std::string &hash, const std::string &message,
                      const std::vector<std::string> &tags, const Json &metrics, bool queued) {
    std::string shortened = hash.substr(0, 7);
    Json data = {{"committed", true},
                 {"hash", hash},
                 {"short", shortened},
                 {"message", message},
                 {"tags", tags},
                 {"metrics", metrics},
                 {"run_id", nullptr},
                 {"queued", queued},
                 {"queued_reason", queued ? Json("upload_deferred") : Json(nullptr)},
                 {"ref_race", nullptr}};
    if (args.json) return answer(args, version, data, "");
    std::string text = coloured("[" + shortened + "] " + message, "32");
    if (!tags.empty()) {
        std::string joined;
        for (const std::string &tag : tags) joined += (joined.empty() ? "" : ", ") + tag;
        text += coloured("  Tags: " + joined, "36");
    }
    if (!metrics.empty()) {
        std::string pairs;
        for (auto it = metrics.begin(); it != metrics.end(); ++it)
            pairs += (pairs.empty() ? "'" : ", '") + it.key() + "': " + repr(it.value());
        text += coloured("  Metrics: {" + pairs + "}", "36");
    }
    if (queued) text += coloured("  Upload deferred \xE2\x80\x94 queued for `av push`", "33");
    return {0, text};
}

// -- commit ------------------------------------------------------------------------------------------------------

// A metric Python would read as the same number; anything else is left to it.
Json metric_value(const std::string &text) {
    static const std::regex integer("-?(0|[1-9][0-9]{0,17})");
    static const std::regex number("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]{1,3})?");
    if (std::regex_match(text, integer)) return Json(std::strtoll(text.c_str(), nullptr, 10));
    if (std::regex_match(text, number)) {
        double value = std::strtod(text.c_str(), nullptr);
        if (std::isfinite(value)) return Json(value);
    }
    fall_back("a metric that is not a plain number");
}

// Text Python prints and quotes the same way: no control characters but the newline, no Unicode line separators.
bool plain_text(const std::string &text) {
    for (unsigned char c : text)
        if ((c < 0x20 && c != '\n') || c == 0x7F) return false;
    return text.find("\xC2\x85") == std::string::npos && text.find("\xE2\x80\xA8") == std::string::npos &&
           text.find("\xE2\x80\xA9") == std::string::npos;
}

// `datetime.now(timezone.utc).isoformat()`.
std::string commit_timestamp() {
    auto now = std::chrono::system_clock::now();
    long long micros =
        std::chrono::duration_cast<std::chrono::microseconds>(now.time_since_epoch()).count() % 1000000;
    std::string text = repo::now_iso();
    std::time_t seconds = std::chrono::system_clock::to_time_t(std::chrono::floor<std::chrono::seconds>(now));
    std::tm utc{};
#ifdef _WIN32
    gmtime_s(&utc, &seconds);
#else
    gmtime_r(&seconds, &utc);
#endif
    char buffer[48];
    std::size_t n = std::strftime(buffer, sizeof buffer, "%Y-%m-%dT%H:%M:%S", &utc);
    if (micros) n += (std::size_t)std::snprintf(buffer + n, sizeof buffer - n, ".%06lld", micros);
    return std::string(buffer, n) + "+00:00";
}

// Python replays a journal that is not fully applied; only an applied, short one may be appended to.
void require_applied_journal(const fs::path &root) {
    std::optional<std::string> data = read_file(root / ".av" / "journal");
    if (!data || data->empty()) return;
    std::vector<Json> records;
    for (std::size_t at = 0; at < data->size();) {
        if (at + 36 > data->size()) fall_back("the journal ends in a torn record");
        std::uint32_t length = 0;
        for (int i = 3; i >= 0; --i) length = (length << 8) | (unsigned char)(*data)[at + (std::size_t)i];
        if (length > data->size() - at - 36) fall_back("the journal ends in a torn record");
        std::string body = data->substr(at + 36, length);
        std::string hex = SHA256::hash_bytes((const uint8_t *)body.data(), body.size()), stored;
        for (std::size_t i = 0; i < 32; ++i) {
            char two[3];
            std::snprintf(two, sizeof two, "%02x", (unsigned char)(*data)[at + 4 + i]);
            stored += two;
        }
        if (hex != stored) fall_back("the journal is damaged");
        records.push_back(Json::parse(body));
        at += 36 + length;
    }
    if (records.size() >= 16) fall_back("the journal is due for a checkpoint");
    for (const Json &record : records)
        if (!fs::exists(root / ".av" / "commits" / (record.at("commit").at("hash").get<std::string>() + ".json")))
            fall_back("the journal has a commit to recover");
    const Json &last = records.back();
    if (read_stripped(root / ".av" / fs::u8path(last.at("ref").get<std::string>())) !=
        last.at("commit").at("hash").get<std::string>())
        fall_back("the journal has a ref to recover");
    if (!last.at("queue").empty() && !fs::exists(root / ".av" / "pending_push"))
        fall_back("the journal has a queue to recover");
}

void update_registry(const fs::path &root, const std::vector<std::string> &tags, const Json &metrics) {
    fs::path path = root / ".av" / "registry.json";
    Json registry = {{"tags", Json::array()}, {"metrics", Json::array()}};
    if (std::optional<std::string> text = read_file(path)) registry = Json::parse(*text);
    auto merged = [](const Json &old, const std::vector<std::string> &more) {
        std::set<std::string> all(more.begin(), more.end());
        for (const Json &item : old) all.insert(item.get<std::string>());
        return Json(std::vector<std::string>(all.begin(), all.end()));
    };
    std::vector<std::string> names;
    for (auto it = metrics.begin(); it != metrics.end(); ++it) names.push_back(it.key());
    Json new_tags = merged(registry.at("tags"), tags), new_metrics = merged(registry.at("metrics"), names);
    if (new_tags == registry["tags"] && new_metrics == registry["metrics"]) return;
    registry["tags"] = new_tags;
    registry["metrics"] = new_metrics;
    write_atomically(path, platform_text(pyjson::dump(registry, Style::Indent2)), true);
}

// actionlog.record(): one line in `.av/actions.jsonl` for the commit, unless AV_ACTION_LOG=0.
void record_action(const fs::path &root, const std::string &hash) {
    if (env("AV_ACTION_LOG") == "0") return;
    std::string actor = env("AV_AUTHOR");
    Json entry = {{"ts", commit_timestamp()},
                  {"actor", actor.empty() ? "anonymous" : actor},
                  {"action", "commit"},
                  {"details", {{"surface", "commit"}, {"exit_code", 0}, {"args", Json::array({hash})}}},
                  {"command", nullptr}};
    // A log that cannot be written never fails the commit it describes.
    repo::write_and_close(root / ".av" / "actions.jsonl",
                          platform_text(pyjson::dump(entry, Style::Spaced) + "\n"), true, false);
}

Outcome commit(const Args &args, const std::string &version) {
    std::optional<std::string> message;
    std::vector<std::string> tags;
    Json metrics = Json::object();
    bool no_upload = false;
    for (std::size_t i = 0; i < args.rest.size(); ++i) {
        const std::string &a = args.rest[i];
        bool has_value = i + 1 < args.rest.size();
        if (a == "--no-upload") {
            no_upload = true;
        } else if ((a == "-m" || a == "--message") && has_value) {
            message = args.rest[++i];
        } else if (a == "--tag" && has_value) {
            tags.push_back(args.rest[++i]);
        } else if (a == "--metric" && has_value) {
            const std::string &pair = args.rest[++i];
            std::size_t equals = pair.find('=');
            std::string key = strip(pair.substr(0, equals));
            if (equals == std::string::npos || key.empty() ||
                key.find_first_of("'\"\\") != std::string::npos ||
                std::any_of(key.begin(), key.end(), [](unsigned char c) { return c < 0x20 || c > 0x7E; }))
                fall_back("an unusual metric");
            metrics[key] = metric_value(pair.substr(equals + 1));
        } else {
            fall_back("an option");
        }
    }
    if (!message || !plain_text(*message) || !std::all_of(tags.begin(), tags.end(), plain_text))
        fall_back("no plain message");
    std::string upload = env("AV_COMMIT_UPLOAD");
    for (char &c : upload) c = (char)std::tolower((unsigned char)c);
    bool defer = no_upload || upload == "0" || upload == "false" || upload == "off";
    for (const char *name : {"AV_RUN_ID", "AV_COMPRESS", "AV_ACCESS_TOKEN"})
        if (!env(name).empty()) fall_back(std::string(name) + " is set");

    fs::path root = find_root();
    for (const char *name : {"run.json", "env_snapshot.json", "keys/signing.pem", "merge_state.json", "last_conflict.json"})
        if (fs::exists(root / ".av" / name)) fall_back(std::string(name) + " exists");
    std::optional<std::string> config_text = read_file(root / ".av" / "config");
    if (!config_text) fall_back("no config");
    Json config = Json::parse(*config_text);
    if (config.value("format", 1) != 1 || config.contains("min_client")) fall_back("a newer repository format");
    if (config.value("compress", std::string("off")) != "off") fall_back("compression is on");
    if (config.contains("remotes") && config["remotes"].contains("cloud") &&
        config["remotes"]["cloud"].value("sync", false))
        fall_back("cloud sync is on");
    std::string project = config.value("project_id", std::string()), url = config.value("remote_url", std::string());
    if (project.empty() || !config.contains("project_name")) fall_back("no project id");
    if (!url.empty()) {
        if (!defer) fall_back("an upload is wanted");
        require_no_stored_credentials();
        if (!config.value("remote_api_token", std::string()).empty() &&
            !config.value("allow_insecure_auth", false) && !net::may_send_credentials(net::parse_url(url)))
            fall_back("a token over plain http");
    }

    repo::FileLock lock(root / ".av" / "lock", 0);
    require_applied_journal(root);
    std::string head = read_stripped(root / ".av" / "HEAD");
    if (head.rfind("ref: refs/heads/", 0) != 0) fall_back("HEAD is detached");
    std::string ref = head.substr(5), branch = ref.substr(ref.find_last_of('/') + 1);
    std::string parent = read_stripped(root / ".av" / fs::u8path(ref));
    if (!parent.empty() && !files::is_object_id(parent)) fall_back("an unreadable branch");

    std::optional<std::string> index_text = read_file(root / ".av" / "index");
    if (!index_text) fall_back("no index");
    Json index = Json::parse(*index_text);
    Json &entries = index.at("entries");
    bool staged = index.contains("removed") && !index["removed"].empty();
    Json tree = Json::object();
    for (auto it = entries.begin(); it != entries.end(); ++it) {
        const Json &e = it.value();
        staged = staged || e.value("staged", false);
        tree[it.key()] = {{"hash", e.at("hash")}, {"size", e.at("size")}, {"type", e.at("type")},
                          {"layers", e.value("layers", Json::array())}, {"chunks", e.value("chunks", Json::array())}};
        if (e.contains("blocks") && e["blocks"].is_string() && !e["blocks"].get<std::string>().empty())
            tree[it.key()]["blocks"] = e["blocks"];
    }
    if (!staged) fall_back("nothing is staged");

    std::string author = env("AV_AUTHOR");
    if (author.empty()) author = config.value("author", std::string());
    Json data = {{"parents", parent.empty() ? Json::array() : Json::array({parent})},
                 {"author", author.empty() ? "anonymous" : author},
                 {"timestamp", commit_timestamp()},
                 {"message", *message},
                 {"tree", tree},
                 {"tags", tags},
                 {"metrics", metrics},
                 {"project_id", project},
                 {"project_name", config["project_name"]}};
    // The hashed form is json.dumps(sort_keys=True); converting through the sorted map type sorts every level.
    Json sorted = nlohmann::json(data);
    std::string canonical = pyjson::dump(sorted, Style::Spaced);
    std::string hash = SHA256::hash_bytes((const uint8_t *)canonical.data(), canonical.size());
    data["hash"] = hash;

    commit::Request request;
    request.root = utf8(root);
    request.hash = hash;
    request.compact = pyjson::dump(data, Style::Compact);
    request.pretty = pyjson::dump(data, Style::Indent2);
    request.ref = ref;
    std::string first = message->substr(0, message->find('\n'));
    std::size_t cut = 0;
    for (int count = 0; cut < first.size() && count < 72; ++count)
        for (++cut; cut < first.size() && ((unsigned char)first[cut] & 0xC0) == 0x80;) ++cut;
    request.action = message->empty() ? "commit" : "commit: " + first.substr(0, cut);
    if (!url.empty()) request.queue.emplace_back(project + "/" + branch, "origin");
    update_registry(root, tags, metrics);
    av::commit::persist(request);

    // Index.clear_staged()
    for (auto &item : entries.items()) item.value()["staged"] = false;
    Json cleared = {{"entries", entries}};  // already in path order, as Python writes it
    write_atomically(root / ".av" / "index", pyjson::dump(cleared, Style::Compact), false);
    record_action(root, hash);
    return answer_commit(args, version, hash, *message, tags, metrics, !url.empty());
}

// -- push --------------------------------------------------------------------------------------------------------

constexpr long long kLargestUpload = 64 * 1024 * 1024;  // Python streams anything larger from disk

void sync_file(const fs::path &path) {
    if (!fs::exists(path)) return;
#ifdef _WIN32
    HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    bool ok = file != INVALID_HANDLE_VALUE && FlushFileBuffers(file);
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
#else
    int fd = ::open(path.c_str(), O_RDONLY);
    bool ok = fd >= 0 && ::fsync(fd) == 0;
    if (fd >= 0) ::close(fd);
#endif
    if (!ok) fall_back("a journalled file cannot be flushed");  // GCOVR_EXCL_LINE an OS fault
}

// journal.checkpoint(): refs and queue may only change once what the journal describes is durable.
void checkpoint_journal(const fs::path &root) {
    fs::path av = root / ".av";
    std::optional<std::string> data = read_file(av / "journal");
    if (!data || data->empty()) return;
    require_applied_journal(root);
    std::set<fs::path> files = {av / "index", av / "pending_push"};
    for (std::size_t at = 0; at < data->size();) {
        std::uint32_t length = 0;
        for (int i = 3; i >= 0; --i) length = (length << 8) | (unsigned char)(*data)[at + (std::size_t)i];
        Json record = Json::parse(data->substr(at + 36, length));
        const std::string hash = record.at("commit").at("hash").get<std::string>();
        const std::string ref = record.at("ref").get<std::string>();
        if (!files::is_object_id(hash) || ref.rfind("refs/heads/", 0) != 0 ||
            !files::rel_path_problem(ref, false).empty())
            fall_back("an unusual journal record");  // GCOVR_EXCL_LINE a forged journal fails the applied check first
        files.insert(av / "commits" / (hash + ".json"));
        files.insert(av / fs::u8path(ref));
        at += 36 + length;
    }
    for (const fs::path &file : files) sync_file(file);
    std::ofstream(av / "journal", std::ios::binary | std::ios::trunc).close();
    sync_file(av / "journal");
}

// The objects a commit's tree names and this store holds (upload_commit_objects).
void collect_objects(const fs::path &repo, const Json &commit, std::set<std::string> &wanted) {
    for (const auto &[path, entry] : read_tree(commit)) {
        std::vector<std::string> parts;
        for (const Json &p : entry.layers) parts.push_back(p.at("hash").get<std::string>());
        for (const Json &p : entry.chunks) parts.push_back(p.at("hash").get<std::string>());
        if (parts.empty()) parts.push_back(entry.hash);
        // Checksum lists ride along (blocklist.entry_digests); one that is missing here is simply not sent.
        if (files::is_object_id(entry.blocks)) parts.push_back(entry.blocks);
        for (const Json &p : entry.layers)
            if (p.contains("blocks") && p["blocks"].is_string() && files::is_object_id(p["blocks"].get<std::string>()))
                parts.push_back(p["blocks"].get<std::string>());
        for (const std::string &hash : parts)
            if (have_object(repo, hash)) wanted.insert(hash);
    }
}

void upload(const Registry &registry, const fs::path &repo, const std::vector<std::string> &hashes) {
    std::atomic<std::size_t> next{0};
    std::mutex mutex;
    std::string failure;
    auto work = [&]() {
        try {
            net::Client client(registry.url, registry.headers, registry.timeout);
            for (std::size_t i; (i = next++) < hashes.size();) {
                const std::string &hash = hashes[i];
                fs::path file = repo / ".av" / "objects" / hash.substr(0, 2) / hash.substr(2);
                if ((long long)fs::file_size(file) > kLargestUpload) throw std::runtime_error("a large object");
                std::optional<std::string> bytes = read_file(file);
                if (!bytes || bytes->rfind(std::string("AVZ\x01", 4), 0) == 0)
                    throw std::runtime_error("a compressed or unreadable object");
                net::Response sent = client.request("POST", "/api/objects/" + hash, *bytes,
                                                    {{"Content-Type", "application/octet-stream"}});
                if (sent.status != 201) throw std::runtime_error("an upload answered " + std::to_string(sent.status));
            }
        } catch (const std::exception &error) {
            std::lock_guard<std::mutex> guard(mutex);
            failure = error.what();
            next = hashes.size();
        }
    };
    std::vector<std::thread> threads;
    for (std::size_t i = 1; i < std::min<std::size_t>(8, hashes.size()); ++i) threads.emplace_back(work);
    if (!hashes.empty()) work();
    for (std::thread &thread : threads) thread.join();
    if (!failure.empty()) fall_back(failure);
}

Outcome push_answer(const Args &args, const std::string &version, long long drained, bool probed,
                    const std::string &text) {
    Json data = {{"drained", drained},  {"still_queued", 0},  {"reachable", probed ? Json(true) : Json(nullptr)},
                 {"tags_pushed", 0},    {"tags_queued", 0},   {"tag_conflicts", Json::array()},
                 {"remote", "origin"}};
    return answer(args, version, data, text);
}

// `av push` of queued commits to the default registry. Any other answer than success is left to Python, which may
// repeat every request: stored objects and commits are accepted again.
Outcome push(const Args &args, const std::string &version) {
    if (!args.rest.empty() && args.rest != std::vector<std::string>{"origin"}) fall_back("an option");
    if (!env("AV_RUN_ID").empty()) fall_back("AV_RUN_ID is set");
    Repository repo = open_repository(true);
    const fs::path av = repo.root / ".av";
    if (repo.config.contains("remotes") && repo.config["remotes"].contains("cloud") &&
        repo.config["remotes"]["cloud"].value("sync", false))
        fall_back("cloud sync is on");
    for (const char *name : {"pending_tags", "env_snapshot.json"})
        if (fs::exists(av / name)) fall_back(std::string(name) + " exists");
    if (!repo.token.empty() && !repo.allow_insecure && !net::may_send_credentials(net::parse_url(repo.url)))
        fall_back("no token over plain http");

    std::optional<repo::FileLock> lock;
    lock.emplace(av / "lock", 0);
    require_applied_journal(repo.root);
    std::optional<std::string> text = read_file(av / "pending_push");
    Json queue = text ? Json::parse(*text) : Json::array();
    if (!queue.is_array()) fall_back("a damaged push queue");
    if (queue.empty())
        return push_answer(args, version, 0, false,
                           coloured("Nothing pending \xE2\x80\x94 all commits are synced.", "32"));
    lock.reset();  // the network is not waited for under the repository lock

    std::vector<Json> entries, commits;
    std::set<std::string> objects;
    for (const Json &entry : queue) {
        if (entry.contains("remote") && entry["remote"] != "origin") fall_back("a commit queued for another remote");
        const std::string hash = entry.at("commit_hash").get<std::string>();
        if (!files::is_object_id(hash)) fall_back("an unusual queue entry");
        std::optional<std::string> stored = read_file(av / "commits" / (hash + ".json"));
        if (!stored) fall_back("a queued commit file is missing");
        entries.push_back(entry);
        commits.push_back(Json::parse(*stored));
        collect_objects(repo.root, commits.back(), objects);
    }

    Registry registry(repo.url, repo.token, repo.allow_insecure);
    const net::Headers json = {{"Content-Type", "application/json"}};
    if (!objects.empty()) {
        Json wanted = Json(std::vector<std::string>(objects.begin(), objects.end()));
        net::Response checked = registry.client->request("POST", "/api/sync/batch-objects",
                                                         pyjson::dump(wanted, Style::Compact), json);
        if (checked.status != 200) fall_back("the object check answered " + std::to_string(checked.status));
        const Json answered = parse_untrusted(checked.body);
        for (const Json &found : answered.at("found")) objects.erase(found.get<std::string>());
        upload(registry, repo.root, std::vector<std::string>(objects.begin(), objects.end()));
    }
    std::set<std::string> delivered;
    for (std::size_t i = 0; i < entries.size(); ++i) {
        net::Response stored = registry.client->request("POST", "/api/commits",
                                                        pyjson::dump(commits[i], Style::Compact), json);
        // A plain-text 409 is this same commit, already stored; a JSON one is a different commit under its hash.
        bool already = stored.status == 409 && stored.body.rfind("{", 0) != 0;
        if (stored.status != 201 && !already) fall_back("the commit answered " + std::to_string(stored.status));
        const Json ref = entries[i].value("ref_name", Json());
        if (ref.is_string() && !ref.get<std::string>().empty()) {
            const std::string name = ref.get<std::string>();
            if (name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-/") !=
                    std::string::npos ||
                name.find("..") != std::string::npos)
                fall_back("an unusual ref name");
            Json body = {{"commit_hash", entries[i]["commit_hash"]}};
            const Json parents = commits[i].value("parents", Json::array());
            if (!parents.empty()) body["expected_hash"] = parents[0];
            net::Response moved = registry.client->request("PUT", "/api/refs/" + name,
                                                           pyjson::dump(body, Style::Compact), json);
            if (moved.status != 200) fall_back("the ref answered " + std::to_string(moved.status));
        }
        delivered.insert(entries[i]["commit_hash"].get<std::string>());
    }

    // remove_pending_push(): what another process queued meanwhile stays.
    lock.emplace(av / "lock", 10000);
    checkpoint_journal(repo.root);
    repo::FileLock queue_lock(av / "queue.lock", 10000);
    Json remaining = Json::array();
    std::optional<std::string> now = read_file(av / "pending_push");
    for (const Json &entry : now ? Json::parse(*now) : Json::array())
        if (!delivered.count(entry.value("commit_hash", std::string())) ||
            entry.value("remote", std::string("origin")) != "origin")
            remaining.push_back(entry);
    if (remaining.empty())
        fs::remove(av / "pending_push");
    else
        write_atomically(av / "pending_push", pyjson::dump(remaining, Style::Compact), true);
    return push_answer(args, version, (long long)delivered.size(), true,
                       coloured("[OK] Pushed " + std::to_string(delivered.size()) + " commit(s) to origin", "32"));
}

// -- status -------------------------------------------------------------------------------------------------------

// `os.stat`'s size and `st_mtime_ns`. A link or anything but a plain file is Python's business.
bool stat_file(const fs::path &path, long long &size, long long &mtime_ns) {
#ifdef _WIN32
    WIN32_FILE_ATTRIBUTE_DATA data;
    if (!GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &data)) return false;
    if (data.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY))
        fall_back("an index path that is not a plain file");
    size = ((long long)data.nFileSizeHigh << 32) | data.nFileSizeLow;
    long long ticks = ((long long)data.ftLastWriteTime.dwHighDateTime << 32) | data.ftLastWriteTime.dwLowDateTime;
    mtime_ns = (ticks - 116444736000000000LL) * 100;
#else
    struct stat data;
    if (::lstat(path.c_str(), &data) != 0) return false;
    if (!S_ISREG(data.st_mode)) fall_back("an index path that is not a plain file");
    size = (long long)data.st_size;
#ifdef __APPLE__
    mtime_ns = (long long)data.st_mtimespec.tv_sec * 1000000000LL + data.st_mtimespec.tv_nsec;
#else
    mtime_ns = (long long)data.st_mtim.tv_sec * 1000000000LL + data.st_mtim.tv_nsec;
#endif
#endif
    return true;
}

// The files `add` would see: core._walk_working.
void walk(const fs::path &folder, const std::string &below, const ignore::Rules &rules, bool default_ignores,
          std::set<std::string> &found) {
    static const std::set<std::string> always = {".av", ".git", "__pycache__"};
    static const std::set<std::string> heavy = {
        "venv", ".venv", "env", "node_modules", "build", "dist", ".tox", ".nox", ".mypy_cache", ".pytest_cache",
        ".ruff_cache", ".eggs", "site-packages", ".ipynb_checkpoints"};
    auto ends_with = [](const std::string &name, const std::string &end) {
        return name.size() >= end.size() && name.compare(name.size() - end.size(), end.size(), end) == 0;
    };
    for (const fs::directory_entry &entry : fs::directory_iterator(folder)) {
        std::string name = utf8(entry.path().filename());
        bool is_dir = entry.is_directory();
        if (is_dir && (always.count(name) || (default_ignores && heavy.count(name)))) continue;
        if (!is_dir && (ends_with(name, ".pyc") || ends_with(name, ".av-pointer"))) continue;
        if (rules.ignored(below + name, name, is_dir)) continue;
        if (entry.is_symlink()) fall_back("a link in the working tree");
        if (is_dir)
            walk(entry.path(), below + name + "/", rules, default_ignores, found);
        else
            found.insert(name.empty() ? name : below + name);
    }
}

Outcome status(const Args &args, const std::string &version) {
    if (!args.rest.empty()) fall_back("an option");
    require_no_stored_credentials();
    for (const char *name : {"AV_NO_NATIVE_NET", "AV_FSMONITOR", "AV_COMMIT_INTENT"})
        if (!env(name).empty()) fall_back(std::string(name) + " is set");
    fs::path root = find_root();
    std::optional<std::string> config_text = read_file(root / ".av" / "config");
    if (!config_text) fall_back("no config");
    Json config = Json::parse(*config_text);
    if (config.value("format", 1) != 1 || config.contains("min_client")) fall_back("a newer repository format");
    require_applied_journal(root);

    std::string head = strip(read_file(root / ".av" / "HEAD").value_or(""));
    std::string branch = head.rfind("ref: refs/heads/", 0) == 0 ? head.substr(head.find_last_of('/') + 1) : "detached";

    ignore::Rules rules;
#ifdef _WIN32
    rules.fold = true;
#endif
    if (std::optional<std::string> text = read_file(root / ".avignore")) rules.add_avignore(*text);
    if (std::optional<std::string> text = read_file(root / ".gitignore")) rules.add_gitignore(*text);
    std::string opt_out = strip(env("AV_NO_DEFAULT_IGNORES"));
    std::transform(opt_out.begin(), opt_out.end(), opt_out.begin(), [](unsigned char c) { return (char)std::tolower(c); });
    std::set<std::string> disk;
    walk(root, "", rules, opt_out != "1" && opt_out != "true" && opt_out != "yes", disk);

    Json index = Json::object();
    if (std::optional<std::string> text = read_file(root / ".av" / "index")) index = Json::parse(*text);
    const Json entries = index.value("entries", Json::object());
    std::set<std::string> staged, modified, deleted, untracked, removed;
    for (auto it = entries.begin(); it != entries.end(); ++it) {
        long long size = 0, mtime_ns = 0;
        bool present = stat_file(root / fs::u8path(it.key()), size, mtime_ns);
        if (!present && !disk.count(it.key()))
            deleted.insert(it.key());
        else {
            if (it.value().value("staged", false)) staged.insert(it.key());  // and modified when edited since `add`
            if (!present || size != it.value().at("size").get<long long>())
                modified.insert(it.key());
            else if (mtime_ns != it.value().at("mtime_ns").get<long long>())
                fall_back("a file's time changed: its content has to be compared");
        }
    }
    for (const std::string &path : disk)
        if (!entries.contains(path)) untracked.insert(path);
    for (const Json &path : index.value("removed", Json::array())) removed.insert(path.get<std::string>());
    for (const char *name : {"last_conflict.json", "merge_state.json"})  // status reports the merge
        if (fs::exists(root / ".av" / name)) fall_back("a merge may be in progress");
    Json queue = Json::array();
    if (std::optional<std::string> text = read_file(root / ".av" / "pending_push")) queue = Json::parse(*text);
    if (!queue.is_array()) fall_back("a damaged push queue");

    auto list = [](const std::set<std::string> &items) {
        Json out = Json::array();
        for (const std::string &item : items) out.push_back(item);
        return out;
    };  // GCOVR_EXCL_LINE - gcov counts the lambda's closing brace as a line of its own
    Json data = {{"branch", branch},           {"staged", list(staged)},       {"modified", list(modified)},
                 {"deleted", list(deleted)},   {"untracked", list(untracked)}, {"removed", list(removed)},
                 {"queued", queue.size()}};
    std::string text = coloured("On branch " + branch + "\n", "1");
    auto section = [&](const char *code, const std::string &title, const std::set<std::string> &items,
                       const std::string &label) {
        if (items.empty()) return;
        text += coloured(title, code);
        for (const std::string &item : items) text += label + item + "\n";
        text += "\n";
    };
    if (!staged.empty() || !removed.empty()) {
        text += coloured("Changes to be committed:", "32");
        for (const std::string &item : staged) text += "  staged:   " + item + "\n";
        for (const std::string &item : removed) text += "  removed:  " + item + "\n";
        text += "\n";
    }
    section("33", "Changes not staged for commit:", modified, "  modified: ");
    section("31", "Deleted files:", deleted, "  deleted:  ");
    section("31", "Untracked files:", untracked, "  ");
    if (staged.empty() && modified.empty() && deleted.empty() && untracked.empty() && removed.empty())
        text += coloured("Nothing to commit, working tree clean", "32");
    return answer(args, version, data, text);
}

}  // namespace

std::optional<Outcome> run(const std::vector<std::string> &argv, const std::string &version, std::string &why) {
    Args args;
    std::size_t i = 0;
    if (argv.size() > 2 && argv[0] == "--output" && (argv[1] == "json" || argv[1] == "text")) {
        args.json = argv[1] == "json";
        i = 2;
    }
    // GCOVR_EXCL_START the launcher only calls this with one of these names present
    const std::set<std::string> native = {"fetch", "clone", "pull", "commit", "status", "push"};
    if (i >= argv.size() || !native.count(argv[i])) {
        why = "not_a_native_command";
        return std::nullopt;
    }
    // GCOVR_EXCL_STOP
    args.command = argv[i];
    args.rest.assign(argv.begin() + (std::ptrdiff_t)i + 1, argv.end());
    try {
        if (args.command == "commit") {
            if (!env("AV_NO_NATIVE_NET").empty()) fall_back("AV_NO_NATIVE_NET is set");
            return commit(args, version);
        }
        if (args.command == "status") return status(args, version);
        require_plain_environment();
        if (args.command == "fetch") return fetch(args, version);
        if (args.command == "clone") return clone(args, version);
        if (args.command == "push") return push(args, version);
        return pull(args, version);
    } catch (const ignore::Unsupported &unsupported) {
        why = unsupported.why;
        return std::nullopt;
    } catch (const std::exception &error) {
        why = error.what();
        return std::nullopt;
    }
}

}  // namespace av::remote
