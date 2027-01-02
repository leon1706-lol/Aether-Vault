"""Scientific readers, numeric comparison, units, notebooks, and the `av inspect` /
`av diff --content` / `av units` commands (V1.8.0). Optional libraries are importorskip'd per
format; the safetensors reader and the CLI paths run on numpy alone."""
import json
import struct
import sys

import pytest
from click.testing import CliRunner

np = pytest.importorskip("numpy")

from python.av_cli.main import cli  # noqa: E402
from python.av_engine.sci import arrays, device, formats, notebook, units  # noqa: E402


def run(*args):
    return CliRunner().invoke(cli, list(args))


def run_json(*args):
    result = CliRunner().invoke(cli, ["--output", "json", *args])
    return result, json.loads(result.output)


def write_safetensors(path, tensors, metadata=None):
    """tensors: {name: (st_dtype, shape, raw_bytes)} -> a valid .safetensors file, no library used."""
    header, blob = {}, b""
    for name, (dtype, shape, raw) in tensors.items():
        header[name] = {"dtype": dtype, "shape": list(shape), "data_offsets": [len(blob), len(blob) + len(raw)]}
        blob += raw
    if metadata:
        header["__metadata__"] = metadata
    head = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(head)) + head + blob)
    return path


# --- readers ----------------------------------------------------------------------

def test_safetensors_reads_without_a_library(tmp_path):
    a = np.arange(6, dtype="float32").reshape(2, 3)
    bf = (np.array([1.0, -2.0, 0.5], dtype="float32").view(np.uint32) >> 16).astype("uint16")
    path = write_safetensors(tmp_path / "m.safetensors", {
        "w": ("F32", (2, 3), a.tobytes()), "b": ("BF16", (3,), bf.tobytes()), "s": ("I64", (), np.int64(7).tobytes()),
        "q": ("F8_E4M3", (2,), b"\x00\x01")}, {"framework": "test"})
    with formats.open_container(path) as box:
        assert box.format == "safetensors" and box.attrs == {"framework": "test"}
        assert box.arrays["w"].shape == (2, 3) and box.arrays["w"].dtype == "float32"
        np.testing.assert_array_equal(box.arrays["w"].read(), a)
        np.testing.assert_array_equal(box.arrays["w"].read(1, 2), a[1:2])
        np.testing.assert_array_equal(box.arrays["b"].read(), [1.0, -2.0, 0.5])  # bfloat16 widened to float32
        assert int(box.arrays["s"].read()) == 7
        assert box.arrays["q"].readable is False and box.arrays["q"].dtype == "float8_e4m3fn"


def test_safetensors_listing_needs_no_numpy(tmp_path, monkeypatch):
    path = write_safetensors(tmp_path / "m.safetensors", {"w": ("F32", (4, 4), bytes(64))})
    monkeypatch.setitem(sys.modules, "numpy", None)  # `import numpy` now raises ImportError
    with formats.open_container(path) as box:
        ref = box.arrays["w"]
        assert ref.shape == (4, 4) and ref.size == 16 and ref.nbytes == 16 * 4  # sizes come from a static table


def test_bad_safetensors_and_unknown_files_are_sci_errors(tmp_path):
    bad = tmp_path / "bad.safetensors"
    bad.write_bytes(b"\x01\x00")
    with pytest.raises(formats.SciError, match="too short"):
        formats.open_container(bad)
    with pytest.raises(formats.SciError, match="no reader"):
        formats.open_container(tmp_path / "x.unknown")
    with pytest.raises(formats.SciError, match="no such file"):
        formats.open_container(tmp_path / "gone.npy")


def test_npy_and_npz(tmp_path):
    arr = np.linspace(0, 1, 12).reshape(3, 4)
    np.save(tmp_path / "a.npy", arr)
    np.savez(tmp_path / "b.npz", x=arr, y=np.arange(5))
    with formats.open_container(tmp_path / "a.npy") as box:
        np.testing.assert_array_equal(box.arrays["a"].read(1, 3), arr[1:3])
    with formats.open_container(tmp_path / "b.npz") as box:
        assert set(box.arrays) == {"x", "y"} and box.arrays["y"].dtype == "int64"
        np.testing.assert_array_equal(box.arrays["x"].read(), arr)


def test_hdf5_netcdf4_and_cgns_are_told_apart(tmp_path):
    h5py = pytest.importorskip("h5py")
    with h5py.File(tmp_path / "p.h5", "w") as f:
        ds = f.create_dataset("flow/pressure", data=np.arange(6.0).reshape(2, 3))
        ds.attrs["units"] = "Pa"
        f.create_dataset("names", data=np.array([b"a", b"b"]))
    with formats.open_container(tmp_path / "p.h5") as box:
        assert box.format == "hdf5" and box.arrays["flow/pressure"].units == "Pa"
        assert box.arrays["names"].readable is False
    with h5py.File(tmp_path / "n.nc", "w") as f:
        f.attrs["_NCProperties"] = "version=2"
        f.create_dataset("t", data=np.arange(3.0))
    with formats.open_container(tmp_path / "n.nc") as box:
        assert box.format == "netcdf4"
    with h5py.File(tmp_path / "s.cgns", "w") as f:
        f.create_group("CGNSLibraryVersion")
        f.create_dataset("Base/Zone/Pressure/ data", data=np.ones(4))
    with formats.open_container(tmp_path / "s.cgns") as box:
        assert box.format == "cgns" and "Base/Zone/Pressure/ data" in box.arrays


def test_classic_netcdf(tmp_path):
    scipy_io = pytest.importorskip("scipy.io")
    path = tmp_path / "c.nc"
    nc = scipy_io.netcdf_file(str(path), "w")
    nc.createDimension("x", 4)
    var = nc.createVariable("temp", "f8", ("x",))
    var[:] = [1.0, 2.0, 3.0, 4.0]
    var.units = "K"
    nc.close()
    assert formats.detect(path) == "netcdf3"
    with formats.open_container(path) as box:
        assert box.arrays["temp"].units == "K"
        np.testing.assert_array_equal(box.arrays["temp"].read(), [1, 2, 3, 4])


def test_fits_image_and_table(tmp_path):
    fits = pytest.importorskip("astropy.io.fits")
    image = fits.PrimaryHDU(np.arange(6, dtype="float32").reshape(2, 3))
    image.header["BUNIT"] = "Jy"
    table = fits.BinTableHDU.from_columns([fits.Column(name="flux", format="D", array=np.array([1.0, 2.0]))])
    fits.HDUList([image, table]).writeto(tmp_path / "s.fits")
    with formats.open_container(tmp_path / "s.fits") as box:
        assert box.arrays["0:PRIMARY"].units == "Jy" and box.arrays["0:PRIMARY"].shape == (2, 3)
        np.testing.assert_array_equal(box.arrays["1:"].read() if "1:" in box.arrays else box.arrays[next(k for k in box.arrays if k.endswith("/flux"))].read(), [1.0, 2.0])


def test_mesh_via_meshio(tmp_path):
    meshio = pytest.importorskip("meshio")
    mesh = meshio.Mesh(np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0.0]]), [("triangle", np.array([[0, 1, 2]]))],
                       point_data={"p": np.array([1.0, 2.0, 3.0])})
    meshio.write(tmp_path / "m.vtu", mesh)
    with formats.open_container(tmp_path / "m.vtu") as box:
        assert box.format == "mesh" and {"points", "cells/triangle", "point_data/p"} <= set(box.arrays)
        np.testing.assert_allclose(box.arrays["point_data/p"].read(), [1, 2, 3])


def test_tables_parquet_arrow_csv(tmp_path):
    pa = pytest.importorskip("pyarrow")
    import pyarrow.csv as pacsv
    import pyarrow.feather as feather
    import pyarrow.parquet as pq

    table = pa.table({"t": [1.0, 2.0, 3.0], "n": [1, 2, 3], "label": ["a", "b", "c"], "ok": [True, False, True]})
    pq.write_table(table, tmp_path / "t.parquet")
    feather.write_feather(table, tmp_path / "t.feather")
    pacsv.write_csv(table, tmp_path / "t.csv")
    for name, kind in (("t.parquet", "parquet"), ("t.feather", "arrow"), ("t.csv", "csv")):
        with formats.open_container(tmp_path / name) as box:
            assert box.format == kind and box.info["rows"] == 3
            np.testing.assert_array_equal(box.arrays["t"].read(), [1.0, 2.0, 3.0])
            assert box.arrays["label"].readable is False and box.arrays["ok"].dtype == "bool"


def test_torch_checkpoint(tmp_path):
    torch = pytest.importorskip("torch")
    torch.save({"model": {"w": torch.arange(6.0).reshape(2, 3), "b": torch.tensor([1.0, 2.0], dtype=torch.bfloat16)}, "step": 3},
               tmp_path / "c.pt")
    with formats.open_container(tmp_path / "c.pt") as box:
        assert box.format == "torch" and box.attrs == {"step": 3}
        assert box.arrays["model.w"].shape == (2, 3) and box.arrays["model.b"].dtype == "bfloat16"
        np.testing.assert_array_equal(box.arrays["model.b"].read(), [1.0, 2.0])


def test_missing_extra_names_the_pip_extra(tmp_path, monkeypatch):
    (tmp_path / "x.h5").write_bytes(b"\x89HDF\r\n\x1a\n")
    monkeypatch.setitem(sys.modules, "h5py", None)
    with pytest.raises(formats.MissingExtra, match=r"pip install aether-vault\[sci\]") as caught:
        formats.open_container(tmp_path / "x.h5")
    assert caught.value.package == "h5py"


# --- numbers ----------------------------------------------------------------------

def test_describe_statistics_match_numpy_across_chunks():
    data = np.random.default_rng(1).normal(3.0, 2.0, size=(1000, 7))
    data[5, 2] = np.nan
    data[9, 1] = np.inf
    ref = arrays.ArrayRef("x", data.shape, "float64", lambda a, b: data[a:b], {"units": "m"})
    whole = arrays.describe(ref)
    chunked = arrays.describe(ref, chunk_bytes=7 * 8 * 13)  # 13 rows per chunk
    good = data[np.isfinite(data)]
    for out in (whole, chunked):
        assert out["nan"] == 1 and out["inf"] == 1 and out["units"] == "m"
        assert out["mean"] == pytest.approx(good.mean()) and out["std"] == pytest.approx(good.std())
        assert out["min"] == pytest.approx(good.min()) and out["max"] == pytest.approx(good.max())


def test_describe_without_stats_and_unreadable():
    ref = arrays.ArrayRef("q", (2,), "float8_e4m3fn", None)
    out = arrays.describe(ref)
    assert out["readable"] is False and "mean" not in out
    assert "mean" not in arrays.describe(arrays.ArrayRef("x", (3,), "float64", lambda a, b: np.arange(3.0)[a:b]), stats=False)


def test_compare_reports_the_right_numbers():
    ref = np.array([1.0, 2.0, 4.0, 0.0])
    new = np.array([1.0, 2.5, 4.0, 0.0])
    out = arrays.compare(new, ref, rtol=1e-6)
    assert out["same_shape"] and not out["allclose"] and out["frac_changed"] == 0.25
    assert out["max_abs"] == pytest.approx(0.5) and out["max_rel"] == pytest.approx(0.5 / 2.5)
    assert out["rel_l2"] == pytest.approx(0.5 / np.linalg.norm(ref))
    assert arrays.compare(new, ref, rtol=0.3)["allclose"] is True  # |0.5| <= 0.3 * |2.0| is false; atol 0
    # a hand-checked tolerance edge: 0.5 <= atol + rtol*2.0 needs rtol >= 0.25
    assert arrays.compare(new, ref, rtol=0.25)["allclose"] is True and arrays.compare(new, ref, rtol=0.2)["allclose"] is False


def test_compare_identical_shapes_nans_and_chunking():
    a = np.arange(60.0).reshape(20, 3)
    b = a.copy()
    assert arrays.compare(a, b)["allclose"] and arrays.compare(a, b)["frac_changed"] == 0.0
    a2, b2 = a.copy(), a.copy()
    a2[3, 1] = b2[3, 1] = np.nan  # both NaN: equal
    assert arrays.compare(a2, b2)["allclose"]
    a2[4, 0] = np.nan  # NaN vs number: infinitely far
    out = arrays.compare(a2, b2)
    assert not out["allclose"] and out["nan_mismatch"] == 1 and out["max_abs"] is None
    c = a + np.linspace(0, 1e-3, a.size).reshape(a.shape)
    chunked, whole = arrays.compare(c, a, chunk_bytes=3 * 8 * 4), arrays.compare(c, a)  # 4 rows per chunk
    for key in ("rel_l2", "l2_diff", "l2_ref"):  # summation order differs by an ulp
        assert chunked.pop(key) == pytest.approx(whole.pop(key), rel=1e-12)
    assert chunked == whole


def test_compare_different_shapes_and_zero_reference():
    out = arrays.compare(np.zeros(3), np.zeros(4))
    assert out["same_shape"] is False and out["allclose"] is False and out["max_abs"] is None
    zero = arrays.compare(np.ones(3), np.zeros(3))
    assert zero["rel_l2"] is None  # infinite relative error is reported as null, never Infinity
    assert arrays.compare(np.zeros(3), np.zeros(3))["rel_l2"] == 0.0


def test_compare_complex_and_ints():
    assert arrays.compare(np.array([1 + 1j]), np.array([1 + 1j]))["allclose"]
    assert arrays.compare(np.array([3]), np.array([2]))["max_abs"] == 1.0


def test_device_resolution(monkeypatch):
    monkeypatch.setattr(device, "cuda_usable", lambda: False)
    assert device.resolve("cpu") == "cpu" and device.resolve("auto") == "cpu"
    with pytest.raises(formats.SciError, match="cuda"):
        device.resolve("cuda")
    monkeypatch.setattr(device, "cuda_usable", lambda: True)
    assert device.resolve("auto") == "cuda" and device.resolve("cuda") == "cuda"
    with pytest.raises(formats.SciError, match="unknown device"):
        device.resolve("tpu")
    monkeypatch.setattr(device, "cuda_usable", lambda: False)
    assert device.resolve(None) == "cpu"  # the default profile's device


def test_cuda_compare_matches_cpu_when_a_gpu_exists():
    if not device.cuda_usable():
        pytest.skip("no CUDA device")
    a = np.random.default_rng(0).normal(size=(64, 64)).astype("float32")
    b = a + 1e-5
    assert arrays.compare(a, b, device="cuda")["max_abs"] == pytest.approx(arrays.compare(a, b, device="cpu")["max_abs"], rel=1e-6)


# --- units ----------------------------------------------------------------------------

def test_unit_conversion_and_dimensions():
    pytest.importorskip("pint")
    assert units.convert(36000, "ft", "m") == pytest.approx(10972.8)
    assert units.convert(0, "degC", "K") == pytest.approx(273.15)
    assert units.convert(1, "kt", "m/s") == pytest.approx(0.514444, rel=1e-4)
    assert units.compatible("psi", "Pa") and not units.compatible("m", "s")
    assert "length" in units.dimensionality("ft")
    with pytest.raises(formats.SciError, match="cannot convert"):
        units.convert(1, "m", "s")
    with pytest.raises(formats.SciError, match="unknown unit"):
        units.parse("furlongs-per-fortnightish")


def test_check_metrics_statuses():
    pytest.importorskip("pint")
    metrics = {"alt": 36000, "alt__unit": "ft", "p": 101325, "p__unit": "Pa", "v": 5.0, "v__unit": "m", "bare": 1}
    rows = {r["key"]: r for r in units.check_metrics(metrics, {"alt": "m", "p": "Pa", "v": "s", "bare": "m", "gone": "m"})}
    assert rows["alt"]["status"] == "converted" and rows["alt"]["converted"] == pytest.approx(10972.8)
    assert rows["p"]["status"] == "ok" and rows["v"]["status"] == "incompatible"
    assert rows["bare"]["status"] == "no_unit" and rows["gone"]["status"] == "no_metric"


# --- notebooks ------------------------------------------------------------------------

def _nb(cells):
    return {"cells": [{"cell_type": t, "source": s.splitlines(True), "outputs": [{"text": "noise"}], "execution_count": 9}
                      for t, s in cells], "nbformat": 4}


def test_notebook_cell_diff_ignores_outputs(tmp_path):
    old = tmp_path / "a.ipynb"
    new = tmp_path / "b.ipynb"
    old.write_text(json.dumps(_nb([("code", "x = 1"), ("markdown", "# Title"), ("code", "print(x)")])), encoding="utf-8")
    new.write_text(json.dumps(_nb([("code", "x = 2"), ("markdown", "# Title"), ("code", "print(x)"), ("code", "y = 3")])), encoding="utf-8")
    out = notebook.diff_cells(notebook.read_cells(str(old)), notebook.read_cells(str(new)))
    assert (out["changed"], out["added"], out["removed"], out["unchanged"]) == (1, 1, 0, 2)
    assert {d["kind"] for d in out["details"]} == {"changed", "added"}
    assert notebook.diff_cells(notebook.read_cells(str(old)), notebook.read_cells(str(old)))["changed"] == 0
    with formats.open_container(old) as box:
        assert box.info == {"cells": 3, "by_type": {"code": 2, "markdown": 1}}


def test_unreadable_notebook(tmp_path):
    (tmp_path / "bad.ipynb").write_text("{nope", encoding="utf-8")
    with pytest.raises(formats.SciError, match="not a readable notebook"):
        notebook.read_cells(str(tmp_path / "bad.ipynb"))


# --- CLI: inspect / diff --content / units ----------------------------------------------

def commit(message, *metrics):
    assert run("add", ".").exit_code == 0
    args = ["commit", "-m", message, "--no-upload"]
    for m in metrics:
        args += ["--metric", m]
    result = run(*args)
    assert result.exit_code == 0, result.output


def test_cli_inspect_a_file_in_text_and_json(repo):
    np.savez(repo / "run.npz", loss=np.array([3.0, 2.0, 1.0]), grid=np.zeros((4, 4)))
    result = run("inspect", "run.npz")
    assert result.exit_code == 0 and "loss" in result.output and "grid" in result.output
    _, env = run_json("inspect", "run.npz", "--match", "lo*")
    assert env["ok"] and env["data"]["format"] == "npz" and [a["name"] for a in env["data"]["arrays"]] == ["loss"]
    assert env["data"]["arrays"][0]["mean"] == pytest.approx(2.0) and env["data"]["arrays_total"] == 2
    _, env = run_json("inspect", "run.npz", "--no-stats")
    assert "mean" not in env["data"]["arrays"][0]


def test_cli_inspect_errors_are_validation(repo):
    result, env = run_json("inspect", "nothing.npz")
    assert result.exit_code == 15 and env["error"]["code"] == "validation"
    (repo / "x.unknown").write_text("x", encoding="utf-8")
    result, env = run_json("inspect", "x.unknown")
    assert result.exit_code == 15 and "no reader" in env["error"]["message"]
    result, env = run_json("inspect", "NOPE:run.npz")
    assert result.exit_code == 15


def test_cli_inspect_reads_a_committed_version(repo):
    np.savez(repo / "run.npz", loss=np.array([3.0, 2.0, 1.0]))
    commit("v1")
    np.savez(repo / "run.npz", loss=np.array([9.0, 9.0, 9.0]))
    commit("v2")
    _, now = run_json("inspect", "HEAD:run.npz")
    _, before = run_json("inspect", "HEAD~1:run.npz")
    assert now["data"]["arrays"][0]["mean"] == pytest.approx(9.0) and before["data"]["arrays"][0]["mean"] == pytest.approx(2.0)
    assert before["data"]["ref"] and before["data"]["ref"] != now["data"]["ref"]
    result, env = run_json("inspect", "HEAD:absent.npz")
    assert result.exit_code == 15 and "not in commit" in env["error"]["message"]


def test_cli_diff_content_reports_the_numbers(repo):
    np.savez(repo / "field.npz", p=np.linspace(0, 1, 100), t=np.arange(10.0), gone=np.zeros(3))
    commit("v1")
    np.savez(repo / "field.npz", p=np.linspace(0, 1, 100) + 1e-3, t=np.arange(10.0), extra=np.ones(2))
    commit("v2")
    plain, env = run_json("diff")
    assert "content" not in env["data"]
    _, env = run_json("diff", "--content")
    (entry,) = env["data"]["content"]
    assert entry["path"] == "field.npz" and entry["arrays_added"] == ["extra"] and entry["arrays_removed"] == ["gone"]
    assert entry["arrays_changed"] == 1 and entry["arrays_unchanged"] == 1
    row = entry["arrays"][0]
    assert row["name"] == "p" and row["max_abs"] == pytest.approx(1e-3) and not row["allclose"]
    _, loose = run_json("diff", "--content", "--atol", "1e-2")
    assert loose["data"]["content"][0]["arrays"][0]["allclose"] is True  # still listed (it changed), but within tolerance
    text = run("diff", "--content")
    assert text.exit_code == 0 and "field.npz" in text.output and "max_abs" in text.output


def test_cli_diff_content_works_for_layered_safetensors(repo):
    a = np.arange(8, dtype="float32")
    b = np.arange(8, dtype="float32") + 1
    write_safetensors(repo / "m.safetensors", {"w": ("F32", (8,), a.tobytes()), "v": ("F32", (8,), a.tobytes())})
    commit("v1")
    write_safetensors(repo / "m.safetensors", {"w": ("F32", (8,), b.tobytes()), "v": ("F32", (8,), a.tobytes())})
    commit("v2")
    _, env = run_json("diff", "--content")
    (entry,) = env["data"]["content"]
    assert entry["format"] == "safetensors" and [r["name"] for r in entry["arrays"]] == ["w"] and entry["arrays_unchanged"] == 1


def test_cli_diff_summarises_changed_notebooks_without_a_flag(repo):
    (repo / "n.ipynb").write_text(json.dumps(_nb([("code", "a = 1"), ("code", "b = 2")])), encoding="utf-8")
    commit("v1")
    (repo / "n.ipynb").write_text(json.dumps(_nb([("code", "a = 1"), ("code", "b = 3"), ("markdown", "done")])), encoding="utf-8")
    commit("v2")
    _, env = run_json("diff")
    (nb,) = env["data"]["notebooks"]
    assert (nb["changed"], nb["added"], nb["unchanged"]) == (1, 1, 1)
    assert "notebook n.ipynb" in run("diff").output


def test_cli_diff_content_device_cuda_without_a_gpu_is_a_clear_error(repo, monkeypatch):
    np.savez(repo / "f.npz", x=np.zeros(3))
    commit("v1")
    np.savez(repo / "f.npz", x=np.ones(3))
    commit("v2")
    monkeypatch.setattr(device, "cuda_usable", lambda: False)
    result, env = run_json("diff", "--content", "--device", "cuda")
    assert result.exit_code == 15 and "cuda" in env["error"]["message"]


def test_cli_units(repo):
    pytest.importorskip("pint")
    _, env = run_json("units", "convert", "36000", "ft", "m")
    assert env["data"]["result"] == pytest.approx(10972.8) and "length" in env["data"]["dimensionality"]
    assert "10972.8" in run("units", "convert", "36000", "ft", "m").output
    result, env = run_json("units", "convert", "1", "m", "s")
    assert result.exit_code == 15
    (repo / "note.txt").write_text("x", encoding="utf-8")
    commit("c", "alt=36000", "alt__unit=ft", "mach=0.8")
    result, env = run_json("units", "check", "--expect", "alt=m")
    assert result.exit_code == 0 and env["data"]["rows"][0]["status"] == "converted"
    result, env = run_json("units", "check", "--expect", "alt=s", "--expect", "mach=1")
    assert result.exit_code == 15 and {r["key"]: r["status"] for r in env["error"]["data"]["rows"]} == {"alt": "incompatible", "mach": "no_unit"}
    (repo / "m.json").write_text(json.dumps({"q": 5, "q__unit": "psi"}), encoding="utf-8")
    _, env = run_json("units", "check", "--file", "m.json", "--expect", "q=Pa")
    assert env["data"]["rows"][0]["converted"] == pytest.approx(34473.8, rel=1e-3)
    assert run("units", "check", "--expect", "bad").exit_code == 15


@pytest.mark.parametrize("header", [b"5", b"[1]", b'{"a":3}', b'{"a":{"dtype":1,"shape":[1],"data_offsets":[0,4]}}',
                                    b'{"a":{"dtype":"F32","shape":"x","data_offsets":[0]}}'])
def test_malformed_safetensors_header_is_a_sci_error(tmp_path, header):
    import struct

    from av_engine.sci import formats

    path = tmp_path / "m.safetensors"
    path.write_bytes(struct.pack("<Q", len(header)) + header)
    with pytest.raises(formats.SciError):
        formats._open_safetensors(str(path))
