"""An older and a newer half must refuse each other clearly, not guess. An older Driver with a newer Lite is held by the
storage contract's signature snapshot (`core/test_storage_contract.py`); a newer Driver with an older Lite cannot be
installed, since it asks for a minimum version."""
from __future__ import annotations

import pytest

from av_driver.core import ipc
from av_driver.errors import DriverError


@pytest.mark.parametrize("protocol", [ipc.PROTOCOL - 1, ipc.PROTOCOL + 1])
def test_a_runtime_of_another_protocol_is_refused_by_name(driver_home, protocol):
    ipc.load_secret(create=True)
    ipc.write_endpoint("nowhere", 1, "9.9.9")
    path = ipc.run_dir() / "endpoint.json"
    path.write_text(path.read_text(encoding="utf-8").replace(f'"protocol": {ipc.PROTOCOL}', f'"protocol": {protocol}'), encoding="utf-8")
    assert f'"protocol": {protocol}' in path.read_text(encoding="utf-8")
    with pytest.raises(DriverError) as caught:
        ipc.Client()
    assert caught.value.code == "format_unsupported" and str(protocol) in str(caught.value)
