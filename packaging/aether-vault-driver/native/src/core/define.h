// Each part of av_driver._core adds its functions to the module here.
#pragma once

#include <pybind11/pybind11.h>

void define_fastread(pybind11::module_& m);
void define_host(pybind11::module_& m);
void define_dokany(pybind11::module_& m);
void define_fuse(pybind11::module_& m);
void define_projfs(pybind11::module_& m);

// Whether the compiled read path holds pieces (or unaccounted reads) for this open file.
bool fastread_armed(unsigned long long mount, unsigned long long context);
void define_tree_index(pybind11::module_& m);
