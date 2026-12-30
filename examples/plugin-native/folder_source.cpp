// An AV source plugin in C++: a folder with one revision. It speaks plugin-protocol-1.0: one JSON object per line on
// standard input and output, file bytes through the folder it was started in, which AV made for it.
// Build: c++ -std=c++17 -I <folder with nlohmann/json.hpp> folder_source.cpp -o folder_source
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

#include "json.hpp"

namespace fs = std::filesystem;
using nlohmann::json;

struct Failure {
    std::string code, message;
};

static fs::path root;

static void send(const json& message) { std::cout << message.dump() << "\n" << std::flush; }

static std::string utf8(const fs::path& path) { return path.generic_u8string(); }

static void use(const std::string& location) {
    const fs::path given = fs::u8path(location);
    if (!fs::is_directory(given)) throw Failure{"not_found", location + " is not a folder"};
    root = fs::canonical(given);
}

// every plain file below the root, in an order that is the same each time
static std::vector<json> files() {
    std::vector<fs::path> found;
    for (const auto& entry : fs::recursive_directory_iterator(root))
        if (!entry.is_symlink() && entry.is_regular_file()) found.push_back(entry.path());
    std::sort(found.begin(), found.end());
    std::vector<json> items;
    for (const auto& path : found)
        items.push_back({{"path", utf8(path.lexically_relative(root))}, {"size", fs::file_size(path)}});
    return items;
}

static json open_file(const json& params) {
    const fs::path path = fs::weakly_canonical(root / fs::u8path(params.at("item").at("path").get<std::string>()));
    const fs::path inside = path.lexically_relative(root);
    if (inside.empty() || *inside.begin() == ".." || !fs::is_regular_file(path))
        throw Failure{"damaged", "no longer a file of the folder"};
    std::ifstream in(path, std::ios::binary);
    in.seekg(params.value("offset", 0LL));
    static unsigned long answers = 0;
    const fs::path target = fs::current_path() / ("answer-" + std::to_string(++answers));
    std::ofstream out(target, std::ios::binary);
    std::vector<char> block(1 << 20);
    while (in.read(block.data(), block.size()), in.gcount() > 0) out.write(block.data(), in.gcount());
    return {{"file", utf8(target)}};
}

static void answer(const json& request) {
    const json id = request.value("id", json());
    const std::string method = request.value("method", "");
    const json params = request.value("params", json::object());
    const auto result = [&](const json& value) { send({{"id", id}, {"result", value}}); };
    const auto stream = [&](const std::vector<json>& items) {
        for (const auto& item : items) send({{"id", id}, {"item", item}});
        send({{"id", id}, {"done", true}});
    };
    if (method == "hello") {
        const json mapping = {{{"source", "file content"}, {"target", "AV file"}},
                              {{"source", "relative path"}, {"target", "AV path"}},
                              {{"source", "modification time"}, {"kind", "not-mapped"}, {"note", "a folder has no history"}}};
        return result({{"protocol", 1}, {"mapping", mapping}});
    }
    if (method == "connect" || method == "close") return result(nullptr);
    if (method == "detect") {
        const std::string location = params.at("location").get<std::string>();
        if (!fs::is_directory(fs::u8path(location))) return result(nullptr);
        return result({{"platform", "folder"}, {"location", location}});
    }
    if (method == "inspect") {
        const std::string location = params.at("location").get<std::string>();
        use(location);
        unsigned long long bytes = 0;
        const auto items = files();
        for (const auto& item : items) bytes += item.at("size").get<unsigned long long>();
        return result({{"platform", "folder"}, {"location", location}, {"revisions", 1}, {"files", items.size()},
                       {"bytes", bytes}});
    }
    if (method == "revisions") {
        std::vector<json> revisions;
        if (params.value("after", json()) != "snapshot")
            revisions.push_back({{"id", "snapshot"}, {"message", "Folder " + utf8(root.filename())},
                                 {"refs", {"heads/main"}}});
        return stream(revisions);
    }
    if (method == "files") return stream(files());
    if (method == "runs") return stream({});
    if (method == "open") return result(open_file(params));
    throw Failure{"unsupported", "unknown method " + method};
}

int main() {
    std::string line;
    while (std::getline(std::cin, line)) {
        json request;
        try {
            request = json::parse(line);
            answer(request);
        } catch (const Failure& failure) {
            send({{"id", request.value("id", json())}, {"error", {{"code", failure.code}, {"message", failure.message}, {"next_step", ""}}}});
        } catch (const std::exception& error) {
            // a line that is not a request leaves nothing that could still be trusted
            send({{"id", nullptr}, {"error", {{"code", "plugin_error"}, {"message", error.what()}, {"next_step", ""}}}});
            return 1;
        }
        if (request.value("method", "") == "close") break;
    }
    return 0;
}
