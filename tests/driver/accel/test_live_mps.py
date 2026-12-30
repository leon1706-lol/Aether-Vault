"""Loading onto Apple's graphics device, through PyTorch. Skipped where there is none."""
from __future__ import annotations

import pytest

from av_driver.accel import loader

torch = pytest.importorskip("torch")
safetensors_torch = pytest.importorskip("safetensors.torch")

pytestmark = pytest.mark.skipif(not torch.backends.mps.is_available(), reason="no Apple graphics device")


def test_a_safetensors_file_loads_onto_the_apple_device(tmp_path):
    want = {"whole": torch.arange(100_000, dtype=torch.int32), "half": torch.linspace(-1, 1, 1001, dtype=torch.float16)}
    safetensors_torch.save_file(want, str(tmp_path / "model.safetensors"))
    got = loader.load_safetensors(tmp_path / "model.safetensors", "mps")
    assert set(got) == set(want)
    for name, value in want.items():
        assert got[name].device.type == "mps" and torch.equal(got[name].cpu(), value)
