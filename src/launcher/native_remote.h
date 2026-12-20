// `av commit`, `av push`, `av clone`, `av pull` and `av fetch` in the native launcher, without starting Python.
#pragma once

#include <optional>
#include <string>
#include <vector>

namespace av::remote {

struct Outcome {
    int exit_code = 0;
    std::string out;  // stdout text, "\n" line ends
};

// The result of the command, or nothing when the Python path must run it (the reason goes into `why`). Handles only
// the plain successful cases it can reproduce exactly; errors are always reported by Python.
std::optional<Outcome> run(const std::vector<std::string> &argv, const std::string &version, std::string &why);

}  // namespace av::remote
