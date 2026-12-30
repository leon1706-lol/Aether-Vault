// Python bindings of the handle table and the unmount rules.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <memory>

#include "define.h"
#include "host.h"

namespace py = pybind11;

void define_host(py::module_& m) {
    py::class_<avhost::Table, std::shared_ptr<avhost::Table>>(m, "HostTable")
        .def(py::init<>())
        .def_property("state", [](const avhost::Table& t) { return t.state.load(); },
                      [](avhost::Table& t, int value) { t.state = value; })
        .def("open", &avhost::Table::open, py::arg("ino"), py::arg("pid") = 0)
        .def("release", &avhost::Table::release)
        .def("quiesce", &avhost::Table::quiesce)
        .def("set_pid", &avhost::Table::set_pid)
        .def("ino", &avhost::Table::ino)
        .def("pid", &avhost::Table::pid)
        .def("changed", &avhost::Table::changed)
        .def("forget", &avhost::Table::forget)
        .def("forgotten", &avhost::Table::forgotten)
        .def("name_changed", &avhost::Table::name_changed)
        .def("folder_changed", &avhost::Table::folder_changed)
        .def("open_count", &avhost::Table::open_count)
        .def("pids", &avhost::Table::pids);
    m.def("may_start_read", &avhost::may_start_read);
    m.def("begin_unmount", &avhost::begin_unmount);
    m.def("finish_unmount", &avhost::finish_unmount);
}
