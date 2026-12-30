// av_driver._core: the compiled parts of AV Driver. The Python modules stay as the other implementation of the same rules.
#include "define.h"

PYBIND11_MODULE(_core, m) {
    m.doc() = "The compiled core of AV Driver.";
    define_fastread(m);
    define_tree_index(m);
    define_host(m);
    define_dokany(m);
    define_fuse(m);
    define_projfs(m);
}
