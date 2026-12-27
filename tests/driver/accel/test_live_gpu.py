"""Every kernel against its processor twin, and whole loads, on the real card."""
from __future__ import annotations

import os
import struct

import pytest

from av_driver.accel import cuda, loader, twins
from av_driver.errors import DriverError

pytestmark = pytest.mark.gpu


@pytest.fixture(scope="module")
def card():
    try:
        session = cuda.CudaSession(0)
    except (DriverError, AttributeError) as error:
        pytest.skip(f"no NVIDIA card: {error}")
    yield session
    session.close()


def upload(session, data: bytes) -> int:
    address = session.alloc(len(data))
    if data:
        handle, view = session.pinned(len(data))
        view[:len(data)] = data
        session.wait(session.copy_in(address, view[:len(data)], session.stream()))
        session.unpin(handle)
    return address


@pytest.mark.parametrize("total,block", [(0, 1 << 20), (1, 64), (55, 64), (56, 64), (64, 64), (3 * (1 << 20) + 17, 1 << 20),
                                         (5000 * 64 + 5, 64)])
def test_checksums(card, total, block):
    data = os.urandom(total)
    count = max(1, -(-total // block))
    out = card.alloc(32 * count)
    source = upload(card, data)
    card.launch("av_sha256_blocks", [("p", source), ("u64", total), ("u64", block), ("u64", count), ("p", out)], count)
    assert card.copy_out(out, 32 * count) == twins.sha256_blocks(data, block)
    card.free(source)
    card.free(out)


@pytest.mark.parametrize("n,stride", [(1, 2), (1001, 2), (4099, 4), (8, 8), (3, 5), ((17 << 20) + 3, 4)])
def test_ungroup(card, n, stride):
    data = os.urandom(n)
    source, out = upload(card, data), card.alloc(n)
    card.launch("av_ungroup", [("p", source), ("p", out), ("u64", n), ("u32", stride)], n)
    assert card.copy_out(out, n) == twins.ungroup(data, stride)
    card.free(source)
    card.free(out)


EDGES = [0, 0x80000000, 0x7F800000, 0xFF800000, 0x7FC00001, 0x7F800001, 1, 0x00800000, 0x33000000, 0x33800000, 0x387FC000,
         0x477FEFFF, 0x477FF000, 0x3F801000, 0x3F803000, 0x3F007FFF, 0x3F008000, 0x3F018000, 0x42FF0000, 0xC0200000]


def floats() -> bytes:
    words = EDGES + list(struct.unpack("<50000I", os.urandom(200000)))
    return struct.pack(f"<{len(words)}I", *words)


@pytest.mark.parametrize("kind,scale", [(0, 1.0), (1, 1.0), (2, 1.0), (3, 1.0), (4, 0.5), (4, 0.013), (5, 0.013)])
def test_conversions(card, kind, scale):
    source_width, width = twins.WIDTHS[kind]
    data = {4: floats(), 2: struct.pack("<65536H", *range(65536)), 1: bytes(range(256))}[source_width]
    count = len(data) // source_width
    source, out = upload(card, data), card.alloc(count * width)
    card.launch("av_convert", [("p", source), ("p", out), ("u64", count), ("u32", kind), ("f32", scale)], count)
    assert card.copy_out(out, count * width) == twins.convert(data, kind, scale)
    card.free(source)
    card.free(out)


@pytest.mark.parametrize("mean,std", [(0.0, 1.0), (0.485, 0.229), (3.3, -7.1), (1.0, 0.0)])
def test_normalize(card, mean, std):
    data = struct.pack("<5000f", *(i * 0.37 - 800 for i in range(5000)))
    source, out = upload(card, data), card.alloc(len(data))
    card.launch("av_normalize", [("p", source), ("p", out), ("u64", 5000), ("f32", mean), ("f32", std)], 5000)
    assert card.copy_out(out, len(data)) == twins.normalize(data, mean, std)
    card.free(source)
    card.free(out)


def test_compare(card):
    data = os.urandom(1 << 20)
    other = bytearray(data)
    for at in (0, 777, len(data) - 1):
        other[at] ^= 1
    first, second, out = upload(card, data), upload(card, bytes(other)), upload(card, bytes(4))
    card.launch("av_compare", [("p", first), ("p", second), ("u64", len(data)), ("p", out)], len(data))
    assert struct.unpack("<I", card.copy_out(out, 4))[0] == 3
    for address in (first, second, out):
        card.free(address)


def test_a_model_arrives_bit_identical_and_repeated_loads_leak_nothing(tmp_path):
    torch = pytest.importorskip("torch")
    st = pytest.importorskip("safetensors.torch")
    if not torch.cuda.is_available():
        pytest.skip("PyTorch sees no card")
    torch.manual_seed(1)
    tensors = {f"layer{i}": torch.randn(512, 1024) for i in range(12)}
    tensors |= {f"small{i}": torch.arange(100 + i) for i in range(40)}
    tensors |= {"empty": torch.zeros(0, 3), "scalar": torch.tensor(3.5), "half": torch.randn(500, dtype=torch.float16),
                "bf": torch.randn(300, dtype=torch.bfloat16), "flag": torch.tensor([True, False])}
    path = tmp_path / "m.safetensors"
    st.save_file(tensors, path)
    for dtype, convert in ((None, None), ("F16", torch.float16), ("BF16", torch.bfloat16)):
        got = loader.load_safetensors(path, "cuda:0", dtype=dtype, verify_device=True)
        for name, value in tensors.items():
            want = value.to(convert) if convert and value.is_floating_point() else value
            assert got[name].dtype == want.dtype and torch.equal(got[name].cpu(), want), (dtype, name)
        del got
    before = torch.cuda.memory_allocated()
    for _ in range(1000):
        loader.load_safetensors(path, "cuda:0", names=["layer0", "small0"], dtype="F16")
    assert torch.cuda.memory_allocated() == before
    session = loader.session_for("cuda:0")
    free = session.free_bytes()
    for _ in range(50):
        loader.load_safetensors(path, "cuda:0", names=["half"], dtype="BF16")
    assert free - session.free_bytes() < 8 << 20
    loader.close_sessions()


def test_a_tensor_without_pytorch_reaches_pytorch_through_dlpack(tmp_path):
    torch = pytest.importorskip("torch")
    st = pytest.importorskip("safetensors.torch")
    if not torch.cuda.is_available():
        pytest.skip("PyTorch sees no card")
    values = torch.randn(64, 32)
    st.save_file({"v": values}, tmp_path / "m.safetensors")
    session = loader.session_for("cuda:0")
    original = loader._torch
    try:
        loader._torch = lambda: None
        got = loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0")["v"]
    finally:
        loader._torch = original
    assert got.session is session and torch.equal(torch.from_dlpack(got).cpu(), values)


def test_a_model_is_bit_identical_on_the_card_without_pytorch(tmp_path, card, monkeypatch):
    from tests.driver.accel.test_pipeline import TENSORS, model_file

    tensors = TENSORS | {"large": ("F32", [3000, 1000])}  # larger than one staging buffer
    expected = model_file(tmp_path / "m.safetensors", tensors)
    monkeypatch.setattr(loader, "_torch", lambda: None)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0", verify_device=True)
    assert {name: tensor.tobytes() for name, tensor in got.items()} == expected
    halved = loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0", names=["large"], dtype="BF16")["large"]
    assert halved.tobytes() == twins.convert(expected["large"], twins.F32_TO_BF16)
    for tensor in [*got.values(), halved]:
        tensor.free()
    loader.close_sessions()


def test_a_model_is_bit_identical_on_an_amd_card(tmp_path, monkeypatch):
    """Loading needs no compiled kernels, so it runs wherever the HIP runtime finds a device."""
    from av_driver.accel import hip
    from tests.driver.accel.test_pipeline import TENSORS, model_file

    try:
        session = hip.HipSession(0)
    except (DriverError, AttributeError) as error:
        pytest.skip(f"no AMD device: {error}")
    expected = model_file(tmp_path / "m.safetensors", TENSORS | {"large": ("F32", [2000, 1000])})
    monkeypatch.setattr(loader, "_torch", lambda: None)
    monkeypatch.setattr(loader, "session_for", lambda device: session)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "hip:0", verify_device=True)
    assert {name: tensor.tobytes() for name, tensor in got.items()} == expected
    for tensor in got.values():
        tensor.free()
    session.close()


def test_more_memory_than_the_card_has_and_a_cancelled_load(tmp_path, card, monkeypatch):
    from tests.driver.accel.test_pipeline import model_file

    with pytest.raises(DriverError) as caught:
        card.alloc(card.device.total_bytes * 2)
    assert caught.value.reason == "disk_full"
    model_file(tmp_path / "m.safetensors", {"a": ("F32", [4_000_000])})
    monkeypatch.setattr(loader, "_torch", lambda: None)
    loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0")  # the streams and the module exist now
    session = loader.session_for("cuda:0")
    free = session.free_bytes()
    for _ in range(20):
        answers = iter([False, False, True])
        with pytest.raises(DriverError, match="cancelled"):
            loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0", chunk=1 << 20, cancelled=lambda answers=answers: next(answers))
    assert free - session.free_bytes() < 8 << 20
    loader.close_sessions()


def test_two_programs_share_the_card(tmp_path):
    import subprocess
    import sys

    from tests.driver.accel.test_pipeline import model_file

    model_file(tmp_path / "m.safetensors", {"a": ("F32", [2_000_000]), "b": ("I64", [1000])})
    program = ("import hashlib,sys\n"
               "from av_driver.accel import loader\n"
               "loader._torch = lambda: None\n"
               "for _ in range(20):\n"
               "    got = loader.load_safetensors(sys.argv[1], 'cuda:0', verify_device=True)\n"
               "    digest = hashlib.sha256(got['a'].tobytes() + got['b'].tobytes()).hexdigest()\n"
               "    for tensor in got.values():\n"
               "        tensor.free()\n"
               "print(digest)\n")
    try:
        cuda.CudaSession(0).close()
    except (DriverError, AttributeError) as error:
        pytest.skip(f"no NVIDIA card: {error}")
    started = [subprocess.Popen([sys.executable, "-c", program, str(tmp_path / "m.safetensors")], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE) for _ in range(2)]
    results = [p.communicate(timeout=300) for p in started]
    assert [p.returncode for p in started] == [0, 0], results
    assert results[0][0] == results[1][0] and len(results[0][0].split()[-1]) == 64


def test_two_programs_use_one_copy_of_a_model(tmp_path, monkeypatch):
    import subprocess
    import sys
    import time

    from av_driver.accel import sharing
    from tests.driver.accel.test_pipeline import model_file

    try:
        cuda.CudaSession(0).close()
    except (DriverError, AttributeError) as error:
        pytest.skip(f"no NVIDIA card: {error}")
    expected = model_file(tmp_path / "m.safetensors", {"a": ("F32", [1_000_000]), "b": ("I64", [3]), "e": ("F32", [0])})
    loader.close_sessions()
    monkeypatch.setattr(loader, "_torch", lambda: None)
    model = sharing.open_shared(tmp_path / "m.safetensors", "cuda:0")
    if not model.shared:
        pytest.skip(model.reason)
    try:
        assert {n: t.tobytes() for n, t in model.tensors.items()} == expected
        model.verify()
        program = ("import sys\nfrom av_driver.accel import loader, sharing\nloader._torch = lambda: None\n"
                   "m = sharing.open_shared(sys.argv[1], 'cuda:0')\nm.verify()\nprint(m.shared, len(m.tensors['a'].tobytes()))\n")
        done = subprocess.run([sys.executable, "-c", program, str(tmp_path / "m.safetensors")], capture_output=True, timeout=200)
        assert done.stdout.split() == [b"True", b"4000000"], done.stderr
        address = sharing.address_of(sharing.spec_of(tmp_path / "m.safetensors", None, None, "cuda:0"))
    finally:
        model.close()
    deadline = time.monotonic() + 30
    session = loader.session_for("cuda:0")
    while sharing.attach(address, sharing.secret(), session) is not None and time.monotonic() < deadline:
        time.sleep(0.2)
    assert sharing.attach(address, sharing.secret(), session) is None  # the owner ended with its last user
    loader.close_sessions()


def test_loading_on_an_amd_card_reads_back_bit_for_bit(tmp_path):
    """With PyTorch built for NVIDIA installed this once handed an NVIDIA address to the AMD runtime and crashed."""
    from tests.driver.accel.test_pipeline import TENSORS, model_file

    try:
        session = loader.session_for("hip:0")
    except (DriverError, AttributeError, OSError) as error:
        pytest.skip(f"no AMD card: {error}")
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "hip:0", verify_device=True)
    held = loader.torch_for("hip")
    for name, raw in expected.items():
        tensor = got[name]
        read = tensor.tobytes() if held is None else tensor.cpu().reshape(-1).view(held.uint8).numpy().tobytes()
        assert read == raw, name
    assert session.device.kind == "hip"

