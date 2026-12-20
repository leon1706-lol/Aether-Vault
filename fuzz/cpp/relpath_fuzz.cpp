// libFuzzer harness for the path rules (src/materialize.cpp): an accepted path stays inside the repository.
#include <cstdint>
#include <cstdlib>
#include <string>

#include "materialize.h"

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    const std::string rel(reinterpret_cast<const char *>(data), size);
    for (bool windows : {false, true}) {
        if (!av::files::rel_path_problem(rel, windows).empty()) continue;
        if (rel.empty() || rel[0] == '/' || rel.find('\\') != std::string::npos) abort();
        const std::string wrapped = "/" + rel + "/";
        if (wrapped.find("/../") != std::string::npos || wrapped.find("/./") != std::string::npos ||
            wrapped.find("//") != std::string::npos)
            abort();
    }
    return 0;
}
