"""The real CUDA and HIP bindings against a driver library made of ordinary memory."""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys

import pytest

from av_driver.accel import cuda, dlpack, hip, loader, pipeline, probe, twins
from av_driver.errors import DriverError
from av_driver.tune import jobs, select
from tests.driver.accel.fakegpu import FakeDriver
from tests.driver.accel.test_pipeline import TENSORS, model_file


def open_session(kind: str, driver: FakeDriver, monkeypatch, index: int = 0):
    monkeypatch.setattr(ctypes, "CDLL", lambda path: driver)
    if kind == "cuda":
        return cuda.CudaSession(index, cuda.Library("fake"))
    monkeypatch.setattr(hip, "kernel_image", lambda name, paths=None: b"compiled for " + name.encode())
    return hip.HipSession(index, hip.HipLibrary(["fake"]))


@pytest.mark.parametrize("kind", ["cuda", "hip"])
def test_a_model_goes_through_the_bindings_and_everything_is_given_back(tmp_path, monkeypatch, kind):
    driver = FakeDriver()
    session = open_session(kind, driver, monkeypatch)
    assert session.device.name == "Fake GPU" and session.device.kind == kind and session.device.free_bytes == driver.total
    expected = model_file(tmp_path / "m.safetensors", TENSORS)
    monkeypatch.setattr(loader, "session_for", lambda device: session)
    monkeypatch.setattr(loader, "_torch", lambda: None)
    got = loader.load_safetensors(tmp_path / "m.safetensors", f"{kind}:0", verify_device=True, chunk=4096)
    assert {name: tensor.tobytes() for name, tensor in got.items()} == expected
    halved = loader.load_safetensors(tmp_path / "m.safetensors", f"{kind}:0", names=["big"], dtype="F16")["big"]
    assert halved.tobytes() == twins.convert(expected["big"], twins.F32_TO_F16)
    loader.load_safetensors(tmp_path / "m.safetensors", f"{kind}:0", chunk=4096)
    assert driver.live["stream"] == 4 and driver.live["event"] == 0 and not driver.pinned  # streams are reused
    for tensor in [*got.values(), halved]:
        tensor.free()
    session.sync()
    session.close()
    assert driver.live == {"stream": 0, "event": 0, "module": 0, "context": 0}
    assert ("hipModuleLaunchKernel" if kind == "hip" else "cuLaunchKernel") in driver.calls
    assert driver.images[0].startswith(b"compiled for" if kind == "hip" else b"//")


def test_every_kernel_gets_its_arguments_as_the_card_expects_them(monkeypatch):
    driver = FakeDriver()
    session = open_session("cuda", driver, monkeypatch)
    data = os.urandom(1000)
    source, out, other = session.alloc(1000), session.alloc(1000), session.alloc(4)
    handle, view = session.pinned(1000)
    view[:] = data
    session.wait(session.copy_in(source, view, session.lanes(1)[0]))
    session.launch("av_sha256_blocks", [("p", source), ("u64", 1000), ("u64", 400), ("u64", 3), ("p", out)], 3)
    assert session.copy_out(out, 96) == twins.sha256_blocks(data, 400)
    session.launch("av_ungroup", [("p", source), ("p", out), ("u64", 1000), ("u32", 4)], 1000)
    assert session.copy_out(out, 1000) == twins.ungroup(data, 4)
    session.launch("av_compare", [("p", source), ("p", out), ("u64", 1000), ("p", other)], 1000)
    assert int.from_bytes(session.copy_out(other, 4), "little") == twins.compare(data, twins.ungroup(data, 4))
    assert session.copy_out(out, 0) == b""
    view.release()
    session.unpin(handle)


@pytest.mark.parametrize("kind", ["cuda", "hip"])
def test_errors_name_the_call_and_running_out_of_memory_is_told_apart(monkeypatch, kind):
    driver = FakeDriver(total=100)
    session = open_session(kind, driver, monkeypatch)
    with pytest.raises(DriverError, match="FAKE_ERROR" if kind == "cuda" else "Malloc") as caught:
        driver.hipGetErrorName = _Named()
        session.alloc(101)
    assert caught.value.reason == "disk_full"
    driver.fail = dict.fromkeys(("cuStreamCreate", "cuStreamCreateWithPriority", "hipStreamCreateWithFlags", "hipStreamCreateWithPriority"), 3)
    with pytest.raises(DriverError) as caught:
        session.stream()
    assert caught.value.reason == "driver_required"


class _Named:
    """`hipGetErrorName`, which returns the text instead of filling it in."""

    restype: object = None

    def __call__(self, code):
        return b"hipMalloc said no"


def test_a_card_that_is_not_there(monkeypatch):
    with pytest.raises(DriverError, match="no graphics card 2"):
        open_session("cuda", FakeDriver(), monkeypatch, index=2)


def test_no_library_at_all(monkeypatch):
    def missing(path):
        raise OSError("not found")

    monkeypatch.setattr(ctypes, "CDLL", missing)
    for make in (cuda.Library, hip.HipLibrary, lambda: hip.compile_kernels(b"", ["x"]), lambda: hip.compile_kernels(b"", [])):
        with pytest.raises(DriverError):
            make()
    assert cuda.library_path().endswith(("nvcuda.dll", "libcuda.so.1")) and hip.library_paths()


def test_library_and_compiler_places(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    assert cuda.library_path().endswith("nvcuda.dll") and [p[-5] for p in hip.library_paths()] == ["7", "6"]
    monkeypatch.delenv("HIP_PATH", raising=False)
    assert hip.compiler_paths() == []
    (tmp_path / "bin").mkdir()
    for name in ("hiprtc0605.dll", "hiprtc-builtins64.dll"):
        (tmp_path / "bin" / name).write_bytes(b"")
    monkeypatch.setenv("HIP_PATH", str(tmp_path))
    assert [os.path.basename(p) for p in hip.compiler_paths()] == ["hiprtc0605.dll"]
    monkeypatch.setattr(sys, "platform", "linux")
    assert cuda.library_path() == "libcuda.so.1" and hip.compiler_paths()[0] == "libhiprtc.so"


class FakeCompiler:
    def __init__(self) -> None:
        self.compiled = 0
        self.fail = False

    def hiprtcCreateProgram(self, out, source, name, count, headers, names):
        out._obj.value = 1
        self.source = source.value
        return 0

    def hiprtcCompileProgram(self, program, count, options):
        self.compiled += 1
        return 1 if self.fail else 0

    def hiprtcGetCodeSize(self, program, out):
        out._obj.value = 4
        return 0

    def hiprtcGetCode(self, program, out):
        out.raw = b"CODE"
        return 0

    def hiprtcDestroyProgram(self, program):
        return 0


def test_compiled_kernels_are_cached_and_a_damaged_cache_is_compiled_again(monkeypatch, tmp_path):
    compiler = FakeCompiler()
    monkeypatch.setattr(ctypes, "CDLL", lambda path: compiler)
    assert hip.kernel_image("card", ["rtc"]) == b"CODE" and hip.kernel_image("card", ["rtc"]) == b"CODE"
    assert compiler.compiled == 1 and compiler.source.startswith(b"//")
    cached = next((hip.driver_home() / "kernels").glob("hip-*.bin"))
    assert cached.read_bytes() == hashlib.sha256(b"CODE").digest() + b"CODE"
    cached.write_bytes(cached.read_bytes()[:-1] + b"X")
    assert hip.kernel_image("card", ["rtc"]) == b"CODE" and compiler.compiled == 2
    hip.kernel_image("another card", ["rtc"])
    assert compiler.compiled == 3
    compiler.fail = True
    with pytest.raises(DriverError, match="cannot be compiled"):
        hip.kernel_image("third card", ["rtc"])


def test_the_session_of_each_device_name_is_made_once(monkeypatch):
    loader.close_sessions()
    driver = FakeDriver()
    monkeypatch.setattr(ctypes, "CDLL", lambda path: driver)
    for name in ("cuda", "cuda:0", "hip:0", "standin"):
        assert loader.session_for(name) is loader.session_for(name)
    assert loader.session_for("cpu") is None and loader.session_for("cuda") is loader.session_for("cuda:0")
    loader.close_sessions()
    assert driver.live["context"] == 0 and not loader._sessions


def test_dlpack_addresses_are_the_real_ones(monkeypatch):
    session = open_session("cuda", FakeDriver(), monkeypatch)
    tensor = dlpack.DeviceTensor(session, session.alloc(16), "F32", (4,), 16)
    capsule = tensor.__dlpack__()
    managed = next(iter(dlpack._alive.values()))[0]
    assert managed.dl_tensor.data == tensor.address and managed.dl_tensor.device.device_type == 2
    assert (managed.dl_tensor.dtype.code, managed.dl_tensor.dtype.bits, managed.dl_tensor.shape[0]) == (2, 32, 4)
    managed.deleter(ctypes.addressof(managed))
    assert not dlpack._alive and capsule is not None
    tensor.free()


def test_an_empty_plan_needs_nothing(monkeypatch):
    session = open_session("cuda", FakeDriver(), monkeypatch)
    assert pipeline.run(session, [], [])["parts"] == 0


def test_the_probe_says_what_works(monkeypatch):
    monkeypatch.setattr(ctypes, "CDLL", lambda path: FakeDriver())
    found = probe.card("cuda")
    assert found["available"] and found["kernels"] and found["devices"][0]["name"] == "Fake GPU" and not found["reason"]

    failing = FakeDriver()
    failing.fail = {"cuLaunchKernel": 1}
    monkeypatch.setattr(ctypes, "CDLL", lambda path: failing)
    found = probe.card("cuda")
    assert found["available"] and found["loading"] and not found["kernels"] and "processor" in found["reason"]

    wrong = FakeDriver()
    monkeypatch.setattr(ctypes, "CDLL", lambda path: wrong)
    monkeypatch.setattr(cuda.CudaSession, "launch", lambda self, name, args, items, stream=None: self.write(args[3][1], b"\1\0\0\0"))
    assert "wrong answer" in probe.card("cuda")["reason"]

    def missing(path):
        raise OSError("no library")

    monkeypatch.setattr(ctypes, "CDLL", missing)
    both = probe.cards()
    assert not both["cuda"]["available"] and not both["hip"]["available"] and both["hip"]["reason"]
    assert select._card() is None


def test_tuning_measures_the_card_when_there_is_one(monkeypatch):
    driver = FakeDriver()
    session = open_session("cuda", driver, monkeypatch)
    facts = {"cpu": {"name": "x"}, "gpu": {"name": "Fake GPU", "driver": "1"}}
    result = select.run([jobs.checksums(session, 4 << 20), jobs.transfer(session, 8 << 20)], facts)
    assert result["choices"]["block_checksums"]["choice"] in ("processor", "graphics card")
    assert all(c["passed"] for job in result["choices"].values() for c in job["candidates"])
    monkeypatch.setattr(probe, "card", lambda kind: {"kernels": True})
    monkeypatch.setattr(probe, "open_card", lambda kind: session)
    assert select._card() is session


def test_a_card_that_stops_working_is_opened_again_and_then_left_out(tmp_path, monkeypatch):
    expected = model_file(tmp_path / "m.safetensors", {"a": ("F32", [10])})
    loader.close_sessions()
    broken, working = FakeDriver(), FakeDriver()
    broken.fail = {"cuMemAlloc_v2": 999, "cuCtxSynchronize": 999, "cuStreamDestroy_v2": 999}
    drivers = [broken, working]
    monkeypatch.setattr(ctypes, "CDLL", lambda path: drivers.pop(0) if len(drivers) > 1 else drivers[0])
    monkeypatch.setattr(loader, "_torch", lambda: None)
    got = loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0")["a"]
    assert got.tobytes() == expected["a"] and got.session.device.kind == "cuda" and "cuMemAlloc_v2" in working.calls
    got.free()
    loader.close_sessions()

    working.fail = {"cuMemAlloc_v2": 999}
    with pytest.warns(UserWarning, match="stopped working"):
        fallback = loader.load_safetensors(tmp_path / "m.safetensors", "cuda:0")["a"]
    assert fallback[2] == expected["a"]
    loader.close_sessions()


def test_a_failing_card_does_not_hide_the_first_error(monkeypatch):
    driver = FakeDriver()
    session = open_session("cuda", driver, monkeypatch)
    target = session.alloc(10)
    driver.fail = {"cuCtxSynchronize": 1}
    with pytest.raises(OSError, match="disk"):
        def broken(view, at):
            raise OSError("disk gone")

        pipeline.run(session, [pipeline.Source(10, broken)], [target])
    with pytest.raises(DriverError, match="cuCtxSynchronize"):
        pipeline.run(session, [pipeline.Source(10, lambda view, at: None)], [target])


def test_streams_fall_back_when_the_card_offers_no_priorities(monkeypatch):
    driver = FakeDriver()
    driver.fail = {"cuCtxGetStreamPriorityRange": 1}
    session = open_session("cuda", driver, monkeypatch)
    session.stream()
    assert "cuStreamCreate" in driver.calls


@pytest.mark.parametrize("kind", ["cuda", "hip"])
def test_allocations_are_handed_to_another_program_by_handle(monkeypatch, kind):
    driver = FakeDriver()
    session = open_session(kind, driver, monkeypatch)
    address = session.alloc(8)
    handle = session.export(address)
    assert len(handle) == 64 and session.open_exported(handle) == address
    session.close_exported(address)
    assert ("hipIpcCloseMemHandle" if kind == "hip" else "cuIpcCloseMemHandle") in driver.calls


def test_a_card_must_pass_the_published_checksums_before_it_is_chosen():
    from av_driver.accel import backend
    from av_driver.tune import jobs

    good = backend.StandinSession()
    jobs.checksum_self_test(good, rounds=50)
    job = jobs.checksums(good, 4 << 20)
    assert jobs.measure(job.candidates[1], job.candidates[0].run(), runs=1)[0]

    class Wrong(backend.StandinSession):
        def copy_out(self, pointer, size):
            return bytes(size)

    with pytest.raises(ValueError, match="checksum of 0 bytes is wrong"):
        jobs.checksum_self_test(Wrong(), rounds=0)
