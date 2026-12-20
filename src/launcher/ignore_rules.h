// The ignore rules of `av status` (core.py: _walk_working, .avignore and the root .gitignore). Only the plain
// subset is handled here: whatever could be read differently by Python (bracket patterns, escapes, non-ASCII text)
// is reported as unsupported, and the caller hands the command to Python.
#pragma once

#include <algorithm>
#include <cstdlib>
#include <string>
#include <vector>

namespace av::ignore {

struct Unsupported {
    const char *why;
};

inline bool plain_ascii(const std::string &text) {
    return std::all_of(text.begin(), text.end(),
                       [](unsigned char c) { return c < 0x80 && (c >= 0x20 || c == '\t' || c == '\r' || c == '\n'); });
}

// fnmatch with `*` and `?` only; `fold` is Windows' case-insensitive normcase.
inline bool glob(const std::string &pattern, const std::string &name, bool fold) {
    auto same = [fold](char a, char b) {
        if (fold && a >= 'A' && a <= 'Z') a = (char)(a + 32);
        if (fold && b >= 'A' && b <= 'Z') b = (char)(b + 32);
        return a == b;
    };
    std::size_t p = 0, n = 0, star = std::string::npos, resume = 0;
    while (n < name.size()) {
        if (p < pattern.size() && pattern[p] == '*') {
            star = p++;
            resume = n;
        } else if (p < pattern.size() && (pattern[p] == '?' || same(pattern[p], name[n]))) {
            ++p;
            ++n;
        } else if (star != std::string::npos) {
            p = star + 1;
            n = ++resume;
        } else {
            return false;
        }
    }
    while (p < pattern.size() && pattern[p] == '*') ++p;
    return p == pattern.size();
}

inline std::vector<std::string> split(const std::string &text, char separator) {
    std::vector<std::string> parts(1);
    for (char c : text) {
        if (c == separator)
            parts.emplace_back();
        else
            parts.back() += c;
    }
    return parts;
}

inline std::vector<std::string> lines_of(std::string text) {
    if (text.rfind("\xEF\xBB\xBF", 0) == 0) text.erase(0, 3);
    if (!plain_ascii(text)) throw Unsupported{"an ignore file Python has to read"};
    std::vector<std::string> lines;
    for (std::string &line : split(text, '\n')) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.find('\r') != std::string::npos) throw Unsupported{"an ignore file Python has to read"};
        lines.push_back(line);
    }
    return lines;
}

struct Rule {
    std::string pattern;
    bool negate = false, dir_only = false, anchored = false;
    std::vector<std::string> segments;
};

struct Rules {
    std::vector<std::string> avignore;
    std::vector<Rule> gitignore;
    bool fold = false;

    bool any() const { return !avignore.empty() || !gitignore.empty(); }

    void add_avignore(const std::string &text) {
        for (std::string line : lines_of(text)) {
            std::size_t from = line.find_first_not_of(" \t"), to = line.find_last_not_of(" \t");
            line = from == std::string::npos ? std::string() : line.substr(from, to - from + 1);
            if (line.empty() || line[0] == '#') continue;
            while (!line.empty() && line.back() == '/') line.pop_back();
            if (line.find_first_of("[\\") != std::string::npos) throw Unsupported{"an ignore pattern"};
            avignore.push_back(line);
        }
    }

    void add_gitignore(const std::string &text) {
        for (std::string line : lines_of(text)) {
            while (!line.empty() && line.back() == ' ') line.pop_back();
            if (line.find_first_of("[\\") != std::string::npos) throw Unsupported{"an ignore pattern"};
            std::size_t from = line.find_first_not_of(" \t");
            if (from == std::string::npos || line[from] == '#') continue;
            Rule rule;
            if (line[0] == '!') {
                rule.negate = true;
                line.erase(0, 1);
            }
            if (!line.empty() && line.back() == '/') {
                rule.dir_only = true;
                line.pop_back();
            }
            if (line.empty()) continue;
            rule.anchored = line.substr(0, line.size() - 1).find('/') != std::string::npos || line[0] == '/';
            line.erase(0, line.find_first_not_of('/') == std::string::npos ? line.size() : line.find_first_not_of('/'));
            if (line.empty()) continue;
            rule.pattern = line;
            rule.segments = split(line, '/');
            gitignore.push_back(rule);
        }
    }

    bool segments_match(const std::vector<std::string> &pattern, std::size_t p, const std::vector<std::string> &path,
                        std::size_t n) const {
        if (p == pattern.size()) return n == path.size();
        if (pattern[p] == "**") {
            if (p + 1 == pattern.size()) return n < path.size();
            for (std::size_t i = n; i <= path.size(); ++i)
                if (segments_match(pattern, p + 1, path, i)) return true;
            return false;
        }
        return n < path.size() && glob(pattern[p], path[n], fold) && segments_match(pattern, p + 1, path, n + 1);
    }

    // `rel` is the path below the repository with `/`, `name` its last part.
    bool ignored(const std::string &rel, const std::string &name, bool is_dir) const {
        if (any() && !plain_ascii(rel)) throw Unsupported{"a non-ASCII name under ignore rules"};
        for (const std::string &pattern : avignore)
            if (glob(pattern, name, fold)) return true;
        bool result = false;
        std::vector<std::string> parts;
        for (const Rule &rule : gitignore) {
            if (rule.dir_only && !is_dir) continue;
            if (rule.anchored && parts.empty()) parts = split(rel, '/');
            if (rule.anchored ? segments_match(rule.segments, 0, parts, 0) : glob(rule.pattern, name, fold))
                result = !rule.negate;
        }
        return result;
    }
};

}  // namespace av::ignore
