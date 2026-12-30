// libFuzzer harness for the Driver's mount index reader: whatever the bytes are, it reads inside them or refuses.
#include <cstdint>
#include <cstdlib>
#include <stdexcept>
#include <string>

#include "../../packaging/aether-vault-driver/native/src/core/tree_index.h"

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    try {
        const avix::Index index(data, size);
        const uint64_t rows = index.count() < 64 ? index.count() : 64;
        for (uint64_t ino = 1; ino <= rows; ++ino) {
            try {
                const avix::Row row = index.row(ino);
                const std::string name(index.name(row));
                const uint64_t found = index.child(row.parent, name);
                if (found && std::string(index.name(index.row(found))) != name) abort();  // a found row has the name asked for
                if (row.kind == avix::FILE_KIND) index.entry(row);
                else index.child(ino, "a");
            } catch (const std::invalid_argument &) {
            }
        }
    } catch (const std::invalid_argument &) {
    }
    return 0;
}
