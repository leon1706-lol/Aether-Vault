"""sci.formats: missing extras, unusual array kinds and unreadable files."""
import sys
import zipfile

import numpy as np
import pytest

from python.av_engine.sci import formats
from python.av_engine.sci.formats import ArrayRef, Container, MissingExtra, SciError, open_container


def test_numpy_missing_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    with pytest.raises(MissingExtra, match="numpy"):
        formats._numpy()
    assert ArrayRef("a", (2,), "weird-dtype", None).itemsize == 8


def test_array_ref_properties():
    unreadable = ArrayRef("s", (), "str", None, {"units": "m"})
    assert unreadable.size == 1 and unreadable.rows == 1 and unreadable.units == "m"
    with pytest.raises(SciError, match="cannot be read"):
        unreadable.read()
    assert ArrayRef("a", (3, 2), "float32", lambda a, b: None).rows == 3
    assert ArrayRef("a", (3,), "float32", None, {"units": 5}).units is None


def test_container_close_swallows_closer_errors():
    box = Container("x", "p")
    box._closers.append(lambda: (_ for _ in ()).throw(RuntimeError()))
    with box:
        pass
    assert not box._closers


def test_detect_unreadable_netcdf(tmp_path):
    assert formats.detect(tmp_path / "missing.nc") is None
    (tmp_path / "c.nc").write_bytes(b"CDF\x01rest")
    assert formats.detect(tmp_path / "c.nc") == "netcdf3"
    (tmp_path / "h.nc").write_bytes(b"\x89HDF")
    assert formats.detect(tmp_path / "h.nc") == "hdf5"


def test_plain_conversions():
    class Big:
        size, shape = 99, (3, 3)

        def tolist(self):
            return []

    assert formats._plain(b"hi") == "hi" and formats._plain(None) is None
    assert formats._plain(np.arange(3)) == [0, 1, 2]
    assert formats._plain(list(range(40))) == list(range(16))
    assert formats._plain(Big()) == "array(3, 3)"
    assert formats._plain(object()).startswith("<object")
    deep = {"a": {"b": {"c": {"d": 1}}}}
    assert isinstance(formats._plain(deep)["a"]["b"]["c"], str)


def test_npz_skips_foreign_members_and_object_arrays(tmp_path):
    path = tmp_path / "a.npz"
    np.savez(path, good=np.arange(4), scalar=np.array(3.0))
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("notes.txt", "x")
    with open_container(path) as box:
        assert set(box.arrays) == {"good", "scalar"}
        assert box.arrays["good"].read(1, 3).tolist() == [1, 2]
        assert float(box.arrays["scalar"].read(0, None)) == 3.0
    obj = tmp_path / "o.npz"
    with zipfile.ZipFile(obj, "w") as z:
        import io

        buffer = io.BytesIO()
        np.save(buffer, np.array([{"a": 1}], dtype=object), allow_pickle=True)
        z.writestr("o.npy", buffer.getvalue())
    with open_container(obj) as box:
        assert box.arrays == {}


def test_hdf5_scalar_compound_and_netcdf4(tmp_path):
    import h5py

    path = tmp_path / "d.h5"
    with h5py.File(path, "w") as f:
        f["scalar"] = 5.0
        f["vec"] = np.arange(4)
        f["text"] = np.array([b"a", b"b"])
        f.create_dataset("rec", data=np.zeros(2, dtype=[("x", "f4"), ("y", "i4")]))
        f.attrs["_NCProperties"] = "x"
    with open_container(path) as box:
        assert box.format == "netcdf4"
        assert float(box.arrays["scalar"].read(0, None)) == 5.0
        assert box.arrays["rec"].dtype == "compound" and not box.arrays["rec"].readable
        assert box.info["non_numeric_datasets"] == 2
    cg = tmp_path / "c.cgns"
    with h5py.File(cg, "w") as f:
        f["CGNSLibraryVersion"] = 1.0
    assert open_container(cg, "hdf5").format == "cgns"


def test_every_missing_extra_is_reported(tmp_path, monkeypatch):
    for kind, module, name in (("hdf5", "h5py", "x.h5"), ("netcdf3", "scipy", "x.nc"), ("fits", "astropy", "x.fits"),
                               ("mesh", "meshio", "x.vtk"), ("parquet", "pyarrow", "x.parquet"),
                               ("arrow", "pyarrow", "x.arrow"), ("csv", "pyarrow", "x.csv"), ("torch", "torch", "x.pt")):
        path = tmp_path / name
        path.write_bytes(b"x")
        with monkeypatch.context() as m:
            m.setitem(sys.modules, module, None)
            for sub in ("pyarrow.parquet", "pyarrow.feather", "pyarrow.csv", "scipy.io", "astropy.io", "astropy.io.fits"):
                m.setitem(sys.modules, sub, None)
            with pytest.raises(SciError):
                open_container(path, kind)


def test_unreadable_files_become_sci_errors(tmp_path):
    bad = tmp_path / "bad.npy"
    bad.write_bytes(b"not numpy")
    with pytest.raises(SciError, match="cannot read as npy"):
        open_container(bad)
    with pytest.raises(SciError, match="no reader"):
        open_container(tmp_path / "x.unknown")
    with pytest.raises(SciError, match="no such file"):
        open_container(tmp_path / "nope.npy")


def test_import_error_inside_reader_is_wrapped(tmp_path, monkeypatch):
    path = tmp_path / "a.npy"
    np.save(path, np.arange(2))

    def boom(p):
        raise ImportError("libfoo.so")

    monkeypatch.setitem(formats._READERS, "npy", boom)
    with pytest.raises(SciError, match="could not be imported"):
        open_container(path)


def test_mesh_cell_data_and_fits_without_data(tmp_path):
    import meshio
    from astropy.io import fits

    mesh = meshio.Mesh(np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0]]), [("triangle", np.array([[0, 1, 2]]))],
                       point_data={"p": np.array([1., 2, 3])}, cell_data={"c": [np.array([4.0])]})
    vtk = tmp_path / "m.vtk"
    meshio.write(vtk, mesh)
    with open_container(vtk) as box:
        assert "cell_data/c/triangle" in box.arrays and "point_data/p" in box.arrays
    path = tmp_path / "f.fits"
    fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(np.arange(6.0).reshape(2, 3), name="IMG")]).writeto(path)
    with open_container(path) as box:
        assert list(box.arrays) == ["1:IMG"]
    table = tmp_path / "t.fits"
    cols = [fits.Column(name="a", format="E", array=np.arange(3, dtype="f4")),
            fits.Column(name="s", format="3A", array=np.array(["x", "y", "z"]))]
    fits.HDUList([fits.PrimaryHDU(), fits.BinTableHDU.from_columns(cols)]).writeto(table)
    with open_container(table) as box:
        assert any(k.endswith("/a") for k in box.arrays) and not any(k.endswith("/s") for k in box.arrays)


def test_torch_checkpoint_shapes_and_failures(tmp_path):
    torch = pytest.importorskip("torch")

    path = tmp_path / "w.pt"
    torch.save({"w": torch.arange(4.0), "bf": torch.ones(2, dtype=torch.bfloat16), "scalar": torch.tensor(2.0),
                "layers": [{"k": torch.zeros(1)}, torch.zeros(2)], "plain": [1, 2], "epoch": 3, "name": "m",
                "cx": torch.zeros(2, dtype=torch.complex32)}, path)
    with open_container(path) as box:
        assert box.attrs["epoch"] == 3 and box.attrs["name"] == "m"
        assert box.arrays["bf"].read(0, None).dtype == np.float32
        assert box.arrays["layers.0.k"].shape == (1,) and "layers.1" in box.arrays
        assert float(box.arrays["scalar"].read(0, None)) == 2.0
        assert not box.arrays["cx"].readable
    bare = tmp_path / "bare.pt"
    torch.save(torch.arange(3.0), bare)
    assert "tensor" in open_container(bare).arrays
    value = tmp_path / "v.pt"
    torch.save(7, value)
    assert open_container(value).attrs["value"] == 7
    evil = tmp_path / "evil.pt"
    import pickle

    class Payload:
        def __reduce__(self):
            return (eval, ("1+1",))

    evil.write_bytes(pickle.dumps(Payload()))
    with pytest.raises(SciError):
        open_container(evil)


def test_table_formats(tmp_path):
    import pyarrow as pa
    import pyarrow.csv as pacsv
    import pyarrow.feather as feather
    import pyarrow.parquet as pq

    table = pa.table({"i": [1, 2, 3], "f": [1.5, 2.5, 3.5], "b": [True, False, True], "s": ["a", "b", "c"],
                      "h": pa.array([1, 2, 3], type=pa.float16())})
    pq.write_table(table, tmp_path / "t.parquet")
    feather.write_feather(table, tmp_path / "t.arrow")
    pacsv.write_csv(table.select(["i", "f", "s"]), tmp_path / "t.csv")
    for name in ("t.parquet", "t.arrow", "t.csv"):
        with open_container(tmp_path / name) as box:
            assert box.info["rows"] == 3
            assert box.arrays["i"].read(0, 2).tolist() == [1, 2]
            assert box.arrays["i"].read(1, 3).tolist() == [2, 3]
            assert not box.arrays["s"].readable


def test_torch_gpu_compare_kernel_matches_the_numpy_one(monkeypatch):
    """The CUDA kernel is plain torch, so it can be checked on CPU by keeping `.to("cuda")` where the data is."""
    torch = pytest.importorskip("torch")
    from python.av_engine.sci import arrays

    move = torch.Tensor.to
    monkeypatch.setattr(torch.Tensor, "to", lambda self, *a, **k: self if a == ("cuda",) else move(self, *a, **k))
    for a, b in ((np.array([1.0, 2.0, np.nan, np.nan]), np.array([1.0, 2.5, np.nan, 4.0])),
                 (np.array([1 + 1j, 2j]), np.array([1 + 1j, 3j])),
                 (np.array([]), np.array([]))):
        assert arrays._chunk_stats_cuda(a, b, 1e-5, 1e-8) == pytest.approx(arrays._chunk_stats_numpy(a, b, 1e-5, 1e-8))
