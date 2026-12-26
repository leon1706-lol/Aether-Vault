"""The whole GPU path on the stand-in backend, so that it is tested on machines without a graphics card."""
from __future__ import annotations

import json
import os
import struct
import sys
import time
import types
import warnings

import pytest

from av_driver.accel import affinity, backend, cuda, direct, dlpack, loader, pipeline, preprocess, twins
from av_driver.errors import DriverError

WIDTH = {"F32": 4, "F16": 2, "BF16": 2, "I64": 8, "BOOL": 1}


def model_file(path, tensors: dict[str, tuple[str, list[int]]]) -> dict[str, bytes]:
    """A safetensors file written by hand: name -> (type, shape). Returns each tensor's bytes."""
    header, data, expected, at = {}, b"", {}, 0
    for name, (dtype, shape) in tensors.items():
        count = WIDTH[dtype]
        for dim in shape:
            count *= dim
        raw = os.urandom(count)
        if dtype == "F32":  # finite values only, so conversions are comparable
            raw = struct.pack(f"<{count // 4}f", *((i % 977) * 0.37 - 180 for i in range(count // 4)))
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [at, at + count]}
        data, expected[name], at = data + raw, raw, at + count
    text = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(text)) + text + data)
    return expected


TENSORS = {"big": ("F32", [300, 41]), "a": ("I64", [3]), "b": ("BF16", [5]), "c": ("F16", [7]), "d": ("BOOL", [2]),
           "empty": ("F32", [0, 4]), "scalar": ("F32", [])}


@pytest.fixture(autouse=True)
def fresh_sessions():
    loader.close_sessions()
    yield
    loader.close_sessions()


@pytest.mark.parametrize("verify", [False, True])
def test_loads_every_tensor_exactly_in_buffers_smaller_than_the_file(tmp_path, verify):
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "standin", chunk=4096, buffers=3, verify_device=verify)
    assert {n: t.tobytes() for n, t in got.items()} == expected
    assert got["big"].shape == (300, 41) and got["scalar"].shape == () and got["big"].dtype == "F32"
    for tensor in got.values():
        tensor.free()
        tensor.free()
    assert loader.session_for("standin").free_bytes() == loader.session_for("standin").device.total_bytes


@pytest.mark.parametrize("target", ["F16", "BF16", "F32"])
def test_converts_floating_tensors_and_leaves_the_others(tmp_path, target):
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "standin", dtype=target)
    for name, (have, _) in TENSORS.items():
        want = expected[name]
        if have.startswith(("F", "BF")) and have != target:
            for kind, _produced in loader.CONVERSIONS[(have, target)]:
                want = twins.convert(want, kind)
        assert got[name].tobytes() == want, name
        assert got[name].dtype == (target if have.startswith(("F", "BF")) else have)
    session = loader.session_for("standin")
    assert len(session.memory.blocks) == len(got)  # the staging blocks of the conversion are gone


def test_processor_loading_and_names(tmp_path):
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "cpu", names=["a", "c"])
    assert set(got) == {"a", "c"}
    values = {n: (t.numpy().tobytes() if hasattr(t, "numpy") else t[2]) for n, t in got.items()}
    assert values == {n: expected[n] for n in ("a", "c")}
    with pytest.raises(DriverError, match="no tensor"):
        loader.load_safetensors(tmp_path / "m.safetensors", "standin", names=["zzz"])
    with pytest.raises(DriverError, match="not a device"):
        loader.load_safetensors(tmp_path / "m.safetensors", "tpu:0")
    with pytest.raises(DriverError, match="not supported"):
        loader.load_safetensors(tmp_path / "m.safetensors", "standin", dtype="F64")


def test_a_full_card_means_smaller_buffers_and_then_the_processor(tmp_path, monkeypatch):
    expected = model_file(tmp_path / "m.safetensors", {"big": ("F32", [1000])})
    small = backend.StandinSession(total_bytes=100)
    monkeypatch.setattr(loader, "session_for", lambda device: small)
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        got = loader.load_safetensors(tmp_path / "m.safetensors", "standin")
    assert "out of memory" in str(seen[0].message) and small.free_bytes() == 100
    value = got["big"]
    assert (value.numpy().tobytes() if hasattr(value, "numpy") else value[2]) == expected["big"]


@pytest.mark.parametrize("bytes_", [b"", b"x" * 7, struct.pack("<Q", 10**9) + b"{}", struct.pack("<Q", 2) + b"[]",
                                    struct.pack("<Q", 62) + json.dumps({"a": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}).encode()])
def test_a_broken_file_is_refused(tmp_path, bytes_):
    (tmp_path / "bad.safetensors").write_bytes(bytes_)
    with pytest.raises(DriverError):
        loader.load_safetensors(tmp_path / "bad.safetensors", "standin")


def test_a_file_that_shrinks_while_loading_is_refused(tmp_path):
    model_file(tmp_path / "m.safetensors", {"a": ("F32", [100])})
    model = loader.open_model(tmp_path / "m.safetensors")
    (tmp_path / "m.safetensors").write_bytes((tmp_path / "m.safetensors").read_bytes()[:-8])
    with pytest.raises(DriverError, match="shorter"):
        model.fill("a", memoryview(bytearray(400)), 0)


def test_cancel_stops_and_releases_the_buffers():
    session = backend.StandinSession()
    target = session.alloc(10_000)
    calls = iter([False, False, True])
    with pytest.raises(DriverError, match="cancelled"):
        pipeline.run(session, [pipeline.Source(10_000, lambda view, at: None)], [target], chunk=1000, buffers=2,
                     cancelled=lambda: next(calls))


def test_a_read_error_is_passed_on_and_verification_catches_a_difference(monkeypatch):
    session = backend.StandinSession()
    target = session.alloc(100)

    def broken(view, at):
        raise OSError("disk gone")

    with pytest.raises(OSError):
        pipeline.run(session, [pipeline.Source(100, broken)], [target])
    monkeypatch.setattr(session, "copy_out", lambda address, size: b"\1" * size)
    with pytest.raises(DriverError, match="differs"):
        pipeline.run(session, [pipeline.Source(100, lambda view, at: None)], [target], verify=True)


def test_load_into_checks_names_and_shapes(tmp_path):
    torch = pytest.importorskip("torch")
    module = torch.nn.Linear(3, 2)
    weights = {"weight": torch.randn(2, 3), "bias": torch.randn(2)}
    st = pytest.importorskip("safetensors.torch")
    st.save_file(weights, tmp_path / "m.safetensors")
    assert loader.load_into(module, tmp_path / "m.safetensors", "cpu") == ["bias", "weight"]
    assert torch.equal(module.weight, weights["weight"])
    with pytest.raises(DriverError, match="differ"):
        loader.load_into(torch.nn.Linear(3, 2, bias=False), tmp_path / "m.safetensors", "cpu")
    with pytest.raises(DriverError, match="shape"):
        loader.load_into(torch.nn.Linear(4, 2), tmp_path / "m.safetensors", "cpu")


def test_device_loader_keeps_order_reports_errors_and_stops_early():
    class Batch:
        def __init__(self, value):
            self.value = value

        def to(self, device, non_blocking=False):
            return (device, self.value)

        def pin_memory(self):
            return self

    items = [{"x": Batch(1)}, [Batch(2), "label"], (Batch(3),)]
    assert list(loader.DeviceLoader(items, "cuda:0")) == [{"x": ("cuda:0", 1)}, [("cuda:0", 2), "label"], (("cuda:0", 3),)]
    assert list(loader.DeviceLoader([Batch(4)], "hip:0")) == [("hip:0", 4)]

    def failing():
        yield 1
        raise KeyError("boom")

    with pytest.raises(KeyError):
        list(loader.DeviceLoader(failing()))
    for value in loader.DeviceLoader(range(1000), prefetch=1):
        if value == 3:
            break


def test_dlpack_export_holds_the_memory_until_the_consumer_is_done():
    session = backend.StandinSession()
    tensor = dlpack.DeviceTensor(session, session.alloc(8), "F32", (2,), 8)
    with tensor:
        assert tensor.__dlpack_device__() == (1, 0)
        capsule = tensor.__dlpack__()
        assert "dltensor" in repr(capsule) and dlpack._alive
        for pointer in list(dlpack._alive):
            dlpack._delete(pointer)
    assert not dlpack._alive and tensor.address == 0


def test_the_kernel_file_is_checked_and_a_machine_without_the_library_says_so(tmp_path, monkeypatch):
    assert cuda.ptx_source().lstrip().startswith(b"//")
    with pytest.raises(DriverError, match="no NVIDIA driver"):
        cuda.Library(str(tmp_path / "nothing.dll"))
    (tmp_path / "checksums.json").write_bytes((cuda.HERE / "checksums.json").read_bytes())
    (tmp_path / "av_kernels.ptx").write_bytes(b"tampered")
    monkeypatch.setattr(cuda, "HERE", tmp_path)
    with pytest.raises(DriverError, match="checksum"):
        cuda.ptx_source()


def test_the_committed_kernels_were_built_from_the_committed_source():
    import hashlib

    recorded = json.loads((cuda.HERE / "checksums.json").read_text(encoding="utf-8"))
    source = (cuda.HERE / "av_kernels.cu").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(source).hexdigest() == recorded["source_sha256"]


def test_launches_cover_every_item_once():
    for name, items in [("av_convert", 0), ("av_convert", 1), ("av_convert", (4 << 20) + 1), ("av_compare", 40 << 20)]:
        covered = 0
        for first, blocks in backend.grids(name, items):
            assert first == covered and blocks >= 1
            covered += min(backend.PER_LAUNCH[name], items - first)
        assert covered == items


@pytest.mark.parametrize("data", [b"", b"a", bytes(range(256)) * 5 + b"xy"])
def test_twins_invert_each_other(data):
    for stride in (1, 2, 4, 8):
        grouped = b"".join(data[lane::stride] for lane in range(stride))
        assert twins.ungroup(grouped, stride) == data
    assert twins.compare(data, data) == 0 and twins.compare(data, data + b"1") == 1


def device_tensor(session, dtype: str, shape: tuple[int, ...], data: bytes) -> dlpack.DeviceTensor:
    tensor = dlpack.DeviceTensor(session, session.alloc(len(data)), dtype, shape, len(data))
    session.write(tensor.address, data)
    return tensor


def test_preparing_data_on_the_card():
    session = backend.StandinSession()
    values = struct.pack("<6f", -300.0, -1.5, 0.0, 0.5, 2.5, 1000.0)
    floats = device_tensor(session, "F32", (2, 3), values)
    quantised = preprocess.convert(floats, "I8", scale=1.0)
    assert quantised.tobytes() == struct.pack("<6b", -128, -2, 0, 0, 2, 127)
    assert preprocess.convert(quantised, "F32", scale=2.0).tobytes() == struct.pack("<6f", -256.0, -4.0, 0.0, 0.0, 4.0, 254.0)
    assert preprocess.convert(floats, "F16").tobytes() == twins.convert(values, twins.F32_TO_F16)
    assert preprocess.convert(floats, "F32").tobytes() == values
    assert preprocess.normalize(floats, 1.0, 2.0).tobytes() == twins.normalize(values, 1.0, 2.0)
    stacked = preprocess.batch([floats, floats])
    assert stacked.shape == (2, 2, 3) and stacked.tobytes() == values * 2
    empty = device_tensor(session, "F32", (0,), b"")
    assert preprocess.convert(empty, "F16").tobytes() == b"" and preprocess.normalize(empty, 0.0, 1.0).tobytes() == b""
    for bad in (lambda: preprocess.convert(floats, "I8"), lambda: preprocess.convert(floats, "I64"),
                lambda: preprocess.convert(quantised, "F16", scale=1.0), lambda: preprocess.normalize(quantised, 0.0, 1.0),
                lambda: preprocess.batch([]), lambda: preprocess.batch([floats, quantised])):
        with pytest.raises(DriverError):
            bad()


def test_preparing_pytorch_tensors_gives_the_same_values():
    torch = pytest.importorskip("torch")
    values = torch.tensor([-300.0, -1.5, 0.5, 2.5, float("nan"), float("inf")])
    quantised = preprocess.convert(values, "I8", scale=1.0)
    assert quantised.tolist() == [-128, -2, 0, 2, 0, 127]
    assert preprocess.convert(quantised, "F32", scale=2.0).tolist() == [-256.0, -4.0, 0.0, 4.0, 0.0, 254.0]
    assert preprocess.convert(values, "F32") is not values and preprocess.convert(values, "BF16").dtype == torch.bfloat16
    assert preprocess.normalize(values[:4], 1.0, 2.0).tolist() == [-150.5, -1.25, -0.25, 0.75]
    assert preprocess.batch([values, values]).shape == (2, 6)
    assert preprocess.apply([values], lambda t: t.shape[0]) == 6
    with pytest.raises(DriverError):
        preprocess.convert(torch.zeros(1, dtype=torch.complex64), "F32")


def test_your_own_function_needs_pytorch(monkeypatch):
    monkeypatch.setattr(preprocess, "_torch", lambda: None)
    with pytest.raises(DriverError, match="PyTorch"):
        preprocess.apply([], lambda: None)


def test_a_card_that_cannot_run_a_kernel_uses_the_processor(monkeypatch):
    session = backend.StandinSession()
    values = struct.pack("<2f", 1.0, 2.0)
    floats = device_tensor(session, "F32", (2,), values)

    def refused(name, args, items, stream=None):
        raise DriverError("driver_required", "no such kernel")

    monkeypatch.setattr(session, "launch", refused)
    with pytest.warns(UserWarning, match="processor"):
        assert preprocess.convert(floats, "F16").tobytes() == twins.convert(values, twins.F32_TO_F16)

    def full(name, args, items, stream=None):
        raise DriverError("disk_full", "no memory")

    monkeypatch.setattr(session, "launch", full)
    with pytest.raises(DriverError, match="no memory"):
        preprocess.normalize(floats, 0.0, 1.0)


def test_prefetch_stays_within_its_memory_budget():
    class Sized:
        def __init__(self, number):
            self.number = number

        def element_size(self):
            return 4

        def nelement(self):
            return 100

    moved = []

    class Counting(loader.DeviceLoader):
        def _move(self, item):
            if isinstance(item, Sized):
                moved.append(item.number)
                return item
            return super()._move(item)

    seen = []
    for item in Counting([Sized(n) for n in range(20)], "standin", prefetch=10, budget=400):
        time.sleep(0.01)
        seen.append(item.number)
        assert len(moved) - len(seen) <= 1  # one batch of 400 bytes waits, no more
    assert seen == list(range(20))
    assert loader._bytes_of({"a": [Sized(1), "x"]}) == 400


def test_apple_and_intel_devices_go_through_pytorch(tmp_path, monkeypatch):
    model_file(tmp_path / "m.safetensors", {"a": ("F32", [3])})
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(loader, "TORCH_ONLY", ("meta",))
    assert loader.load_safetensors(tmp_path / "m.safetensors", "meta")["a"].device.type == "meta"
    monkeypatch.setattr(loader, "_torch", lambda: None)
    with pytest.raises(DriverError, match="needs PyTorch"):
        loader.load_safetensors(tmp_path / "m.safetensors", "meta")
    assert torch.__version__


def test_readers_are_pinned_to_the_cores_next_to_the_card(tmp_path, monkeypatch):
    assert affinity.parse_cpus("0-2,5\n") == {0, 1, 2, 5} and affinity.parse_cpus("") == set()
    device = tmp_path / "card0"
    device.mkdir()
    (device / "numa_node").write_text("1")
    (device / "local_cpulist").write_text("2-3")
    monkeypatch.setattr(affinity, "SYSFS", tmp_path)
    assert affinity.cpus_near("card0") == {2, 3} and affinity.cpus_near("") == set() == affinity.cpus_near("none")
    pinned = []
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1, 2}, raising=False)
    monkeypatch.setattr(os, "sched_setaffinity", lambda pid, cpus: pinned.append(cpus), raising=False)
    affinity.near("card0")
    affinity.near("")
    assert pinned == [{2}]
    (device / "numa_node").write_text("-1")
    assert affinity.cpus_near("card0") == set()


def test_direct_storage_access_is_opt_in_and_falls_back(tmp_path, monkeypatch):
    expected = model_file(tmp_path / "m.safetensors", {"a": ("F32", [4]), "none": ("F32", [0])})
    monkeypatch.setattr(sys, "platform", "win32")
    assert "Linux only" in direct.available()
    with pytest.warns(UserWarning, match="normal way"):
        got = direct.load(tmp_path / "m.safetensors", "cpu")
    assert set(got) == set(expected)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(loader, "_torch", lambda: None)
    assert "PyTorch" in direct.available()


def test_direct_storage_access_reads_each_tensor_at_its_place(tmp_path, monkeypatch):
    expected = model_file(tmp_path / "m.safetensors", {"a": ("F32", [4]), "b": ("I64", [2]), "none": ("F32", [0])})
    wanted = []

    class Future:
        def __init__(self, size):
            self.size = size

        def get(self):
            return self.size

    class CuFile:
        short = False

        def __init__(self, path, mode):
            self.data = open(path, "rb").read()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def pread(self, target, size, file_offset):
            wanted.append(self.data[file_offset:file_offset + size])
            return Future(size - 1 if CuFile.short else size)

    class Torch:
        float32 = "f32"
        int64 = "i64"

        def empty(self, shape, dtype, device):
            return (shape, dtype, device)

    monkeypatch.setitem(sys.modules, "kvikio", types.SimpleNamespace(CuFile=CuFile))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(loader, "_torch", lambda: Torch())
    assert direct.available() == ""
    got = direct.load(tmp_path / "m.safetensors", "cuda:0")
    assert got["a"] == ((4,), "f32", "cuda:0") and wanted == [expected["a"], expected["b"]]
    CuFile.short = True
    with pytest.raises(DriverError, match="shorter"):
        direct.load(tmp_path / "m.safetensors", "cuda:0", ["a"])
    monkeypatch.setitem(sys.modules, "kvikio", None)
    assert "kvikio" in direct.available()


def amd_torch():
    torch = types.SimpleNamespace(float32="f32", version=types.SimpleNamespace(hip="6.0"))
    torch.empty = lambda shape, dtype, device: types.SimpleNamespace(data_ptr=lambda: 0)
    return torch


def test_an_amd_device_without_an_amd_build_and_damaged_direct_reads(tmp_path, monkeypatch):
    from av_driver.accel import hipfile

    model_file(tmp_path / "m.safetensors", {"a": ("F32", [4])})
    monkeypatch.setattr(direct, "available", lambda: "")
    monkeypatch.setattr(loader, "_torch", lambda: types.SimpleNamespace(version=types.SimpleNamespace(hip=None)))
    monkeypatch.setattr(loader, "load_safetensors", lambda path, device, names: {"normal": device})
    with pytest.warns(UserWarning, match="not built for AMD"):
        assert direct.load(tmp_path / "m.safetensors", "hip:0") == {"normal": "hip:0"}

    class Damaged:
        def __init__(self, *_):
            raise DriverError("integrity_failed", "not the bytes")

    monkeypatch.setattr(loader, "_torch", amd_torch)
    monkeypatch.setattr(hipfile, "load_library", lambda: object())
    monkeypatch.setattr(hipfile, "HipFile", Damaged)
    with pytest.raises(DriverError, match="not the bytes"):
        direct.load(tmp_path / "m.safetensors", "cuda:0")


def test_hipfile_without_the_library_and_without_direct_access(tmp_path, monkeypatch):
    from av_driver.accel import hipfile

    assert hipfile.load_library((str(tmp_path / "absent.so"),)) is None
    (tmp_path / "f").write_bytes(b"abc")
    real, opened = os.open, []

    def no_direct(path, flags, *rest):
        opened.append(flags)
        if len(opened) == 1:
            raise OSError("no direct access here")
        return real(path, flags, *rest)

    monkeypatch.setattr(hipfile.os, "open", no_direct)
    library = types.SimpleNamespace(hipFileHandleRegister=lambda *a: types.SimpleNamespace(err=0, hip_drv_err=0),
                                    hipFileHandleDeregister=lambda *a: None)
    with hipfile.HipFile(tmp_path / "f", library) as source:
        assert source.direct == 0 and len(opened) == 2


def test_a_module_cannot_be_filled_on_a_device_pytorch_cannot_hold(tmp_path, monkeypatch):
    from av_driver.accel import dlpack

    model_file(tmp_path / "m.safetensors", {"a": ("F32", [4])})
    module = types.SimpleNamespace(state_dict=lambda: {"a": types.SimpleNamespace(shape=(4,))})
    held = dlpack.DeviceTensor.__new__(dlpack.DeviceTensor)
    monkeypatch.setattr(loader, "load_safetensors", lambda source, device, **options: {"a": held})
    with pytest.raises(DriverError, match="cannot hold tensors"):
        loader.load_into(module, tmp_path / "m.safetensors", "cuda:0")
