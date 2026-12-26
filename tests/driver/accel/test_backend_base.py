"""What a backend, source or service that lacks an operation says."""
from __future__ import annotations

import pytest

from av_driver.accel import backend
from av_driver.errors import DriverError
from av_driver.peer import server
from av_sdk import storage


def test_an_operation_a_backend_lacks_is_refused_by_name():
    bare = backend.Session()
    bare.device = backend.Device(0, "x", 0, 0, "other")
    assert bare.pci_bus() == ""
    calls = [("alloc", (1,)), ("free", (0,)), ("pinned", (1,)), ("unpin", (None,)), ("stream", ()),
             ("copy_in", (0, memoryview(b""), None)), ("wait", (None,)), ("copy_out", (0, 0)), ("launch", ("k", [], 0)),
             ("export", (0,)), ("open_exported", (b"",)), ("close_exported", (0,)), ("sync", ()), ("free_bytes", ()),
             ("close", ())]
    for name, args in calls:
        with pytest.raises(DriverError, match=f"the other backend has no {name}"):
            getattr(bare, name)(*args)


def test_an_operation_a_source_or_a_peer_service_lacks_is_refused_by_name():
    source = storage.ObjectSource()
    for name, args in (("capabilities", ()), ("has", ("d",)), ("read", ("d",)), ("fetch", ("d", None))):
        with pytest.raises(storage.StorageError, match=f"has no {name}"):
            getattr(source, name)(*args)
    for name, args in (("handle", (None, {})), ("trusted", ())):
        with pytest.raises(DriverError, match=f"has no {name}"):
            getattr(server.Service(), name)(*args)
