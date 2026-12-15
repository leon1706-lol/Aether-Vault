"""Readers for the array-bearing file formats research artifacts come in. Each reader returns a
`Container` whose arrays are lazy `ArrayRef`s (shape/dtype/attrs known up front, data read in
row slices on demand), so a multi-GB checkpoint is inspected and compared without loading it.

safetensors needs nothing beyond the standard library to *list* tensors; reading values needs
numpy. Every other format needs its library (extra `sci`); a missing one raises `MissingExtra`.
"""
from __future__ import annotations

import contextlib
import io
import json
import math
import os
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

#: extension -> reader key. `.nc`/`.cdf` is resolved by magic (classic netCDF vs HDF5-based).
EXTENSIONS = {
    ".safetensors": "safetensors", ".npy": "npy", ".npz": "npz",
    ".h5": "hdf5", ".hdf5": "hdf5", ".hdf": "hdf5", ".he5": "hdf5", ".cgns": "hdf5",
    ".nc": "netcdf", ".nc4": "netcdf", ".cdf": "netcdf",
    ".fits": "fits", ".fit": "fits", ".fts": "fits",
    ".vtk": "mesh", ".vtu": "mesh", ".vtp": "mesh", ".stl": "mesh", ".msh": "mesh", ".med": "mesh",
    ".xdmf": "mesh", ".ply": "mesh", ".off": "mesh", ".su2": "mesh",
    ".parquet": "parquet", ".feather": "arrow", ".arrow": "arrow", ".csv": "csv",
    ".pt": "torch", ".pth": "torch", ".ckpt": "torch",
    ".ipynb": "notebook",
}

_SAFETENSORS_DTYPES = {
    "F64": "float64", "F32": "float32", "F16": "float16", "BF16": "bfloat16",
    "I64": "int64", "I32": "int32", "I16": "int16", "I8": "int8",
    "U64": "uint64", "U32": "uint32", "U16": "uint16", "U8": "uint8", "BOOL": "bool",
    "F8_E4M3": "float8_e4m3fn", "F8_E5M2": "float8_e5m2",
}
_UNIT_KEYS = ("units", "unit", "Units", "Unit", "BUNIT", "bunit")
#: Sizes known without numpy, so a file can be listed (shapes, bytes) on a bare install.
_ITEMSIZE = {"float64": 8, "float32": 4, "float16": 2, "bfloat16": 2, "float8_e4m3fn": 1, "float8_e5m2": 1,
             "int64": 8, "int32": 4, "int16": 2, "int8": 1, "uint64": 8, "uint32": 4, "uint16": 2, "uint8": 1,
             "bool": 1, "complex64": 8, "complex128": 16}


class SciError(Exception):
    """A file that cannot be read or compared: the message is the one line a command reports."""


class MissingExtra(SciError):
    def __init__(self, package: str, extra: str = "sci", reading: str = ""):
        self.package, self.extra = package, extra
        what = f" to read {reading}" if reading else ""
        super().__init__(f"{package} is needed{what}: pip install aether-vault[{extra}]")


def _numpy():
    try:
        import numpy as np
    except ImportError:
        raise MissingExtra("numpy", "sci", "array values") from None
    return np


class ArrayRef:
    """A named array: shape/dtype/attrs now, values on demand in slices along axis 0."""

    __slots__ = ("name", "shape", "dtype", "attrs", "_read", "readable")

    def __init__(self, name: str, shape: tuple, dtype: str, read: Callable[[int, int | None], Any] | None,
                 attrs: dict | None = None):
        self.name, self.shape, self.dtype = name, tuple(int(s) for s in shape), str(dtype)
        self._read, self.attrs, self.readable = read, attrs or {}, read is not None

    @property
    def size(self) -> int:
        return math.prod(self.shape) if self.shape else 1

    @property
    def itemsize(self) -> int:
        if self.dtype in _ITEMSIZE:
            return _ITEMSIZE[self.dtype]
        try:
            return _numpy().dtype(self.dtype).itemsize
        except (TypeError, SciError):
            return 8

    @property
    def nbytes(self) -> int:
        return self.size * self.itemsize

    @property
    def units(self) -> str | None:
        for key in _UNIT_KEYS:
            value = self.attrs.get(key)
            if isinstance(value, str) and value:
                return value
        return None

    def read(self, start: int = 0, stop: int | None = None):
        if not self.readable:
            raise SciError(f"{self.name}: dtype {self.dtype} cannot be read as numbers")
        return self._read(start, stop)

    @property
    def rows(self) -> int:
        return self.shape[0] if self.shape else 1


@dataclass
class Container:
    format: str
    path: str
    arrays: dict[str, ArrayRef] = field(default_factory=dict)
    attrs: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)
    _closers: list = field(default_factory=list, repr=False)

    def close(self) -> None:
        for closer in self._closers:
            try:
                closer()
            except Exception:
                pass
        self._closers.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def detect(path: str | Path) -> str | None:
    """The reader key for `path` (None for a file this module cannot read)."""
    kind = EXTENSIONS.get(Path(path).suffix.lower())
    if kind == "netcdf":
        try:
            with open(path, "rb") as handle:
                kind = "netcdf3" if handle.read(3) == b"CDF" else "hdf5"
        except OSError:
            return None
    return kind


def _plain(value: Any, depth: int = 0) -> Any:
    """An attribute value as JSON-safe plain data (bytes decoded, numpy scalars unwrapped, big arrays summarised)."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (str, bool, int, float)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _plain(v, depth + 1) for k, v in list(value.items())[:50]} if depth < 3 else str(value)[:200]
    if hasattr(value, "tolist") and getattr(value, "size", 0) <= 16:
        return _plain(value.tolist(), depth + 1)
    if isinstance(value, (list, tuple)):
        return [_plain(v, depth + 1) for v in value[:16]]
    if hasattr(value, "shape"):
        return f"array{tuple(value.shape)}"
    return str(value)[:200]


# --- safetensors: header parsed by hand, values read with numpy only when asked -------------

def _open_safetensors(path: str) -> Container:
    with open(path, "rb") as handle:
        raw = handle.read(8)
        if len(raw) < 8:
            raise SciError(f"{path}: not a safetensors file (too short)")
        header_len = int.from_bytes(raw, "little")
        if header_len <= 0 or header_len > 100_000_000:
            raise SciError(f"{path}: not a safetensors file (bad header length)")
        try:
            header = json.loads(handle.read(header_len))
        except ValueError:
            raise SciError(f"{path}: not a safetensors file (header is not JSON)") from None
    if not isinstance(header, dict):
        raise SciError(f"{path}: not a safetensors file (header is not an object)")
    base = 8 + header_len
    meta = header.pop("__metadata__", {}) or {}
    box = Container("safetensors", path, attrs=_plain(meta) if isinstance(meta, dict) else {})
    for name, spec in header.items():
        try:
            dtype = _SAFETENSORS_DTYPES.get(spec["dtype"], spec["dtype"].lower())
            shape = tuple(int(n) for n in spec["shape"])
            begin, end = spec["data_offsets"]
            begin, end = int(begin), int(end)
        except (TypeError, KeyError, ValueError, AttributeError):
            raise SciError(f"{path}: malformed safetensors entry {name!r}") from None
        readable = dtype in ("float64", "float32", "float16", "bfloat16", "int64", "int32", "int16", "int8",
                             "uint64", "uint32", "uint16", "uint8", "bool")
        box.arrays[name] = ArrayRef(name, shape, dtype, _safetensors_reader(path, base + begin, shape, dtype) if readable else None)
    return box


def _safetensors_reader(path: str, offset: int, shape: tuple, dtype: str):
    def read(start: int, stop: int | None):
        np = _numpy()
        rows = shape[0] if shape else 1
        stop = rows if stop is None else min(stop, rows)
        row_elems = math.prod(shape[1:]) if len(shape) > 1 else 1
        raw_dtype = np.uint16 if dtype == "bfloat16" else np.dtype(dtype)
        count = max(0, stop - start) * row_elems
        if not shape:
            count, start = 1, 0
        data = np.fromfile(path, dtype=raw_dtype, count=count, offset=offset + start * row_elems * np.dtype(raw_dtype).itemsize)
        if dtype == "bfloat16":
            data = (data.astype(np.uint32) << 16).view(np.float32)
        return data.reshape((max(0, stop - start),) + tuple(shape[1:])) if shape else data.reshape(())
    return read


# --- numpy --------------------------------------------------------------------------------

def _open_npy(path: str) -> Container:
    np = _numpy()
    array = np.load(path, mmap_mode="r", allow_pickle=False)
    box = Container("npy", path)
    name = Path(path).stem
    box.arrays[name] = ArrayRef(name, array.shape, str(array.dtype), lambda a, b: np.asarray(array[a:b]) if array.ndim else np.asarray(array))
    box._closers.append(lambda: getattr(array, "_mmap", None) and array._mmap.close())
    return box


def _open_npz(path: str) -> Container:
    np = _numpy()
    box = Container("npz", path)
    archive = zipfile.ZipFile(path)
    box._closers.append(archive.close)
    for member in archive.namelist():
        if not member.endswith(".npy"):
            continue
        name = member[:-4]
        with archive.open(member) as handle:
            version = np.lib.format.read_magic(handle)
            shape, _, dtype = (np.lib.format.read_array_header_1_0(handle) if version == (1, 0)
                               else np.lib.format.read_array_header_2_0(handle))
        if dtype.hasobject:
            continue
        cache: dict = {}

        def read(a, b, member=member, cache=cache):
            if "a" not in cache:
                with archive.open(member) as fh:
                    cache["a"] = np.lib.format.read_array(fh, allow_pickle=False)
            arr = cache["a"]
            return arr[a:b] if arr.ndim else arr
        box.arrays[name] = ArrayRef(name, shape, str(dtype), read)
    return box


# --- HDF5 family (HDF5, NetCDF4, CGNS) ----------------------------------------------------

def _open_hdf5(path: str) -> Container:
    try:
        import h5py
    except ImportError:
        raise MissingExtra("h5py", "sci", "HDF5/NetCDF4/CGNS files") from None
    _numpy()
    handle = h5py.File(path, "r")
    attrs = {k: _plain(v) for k, v in handle.attrs.items()}
    kind = "netcdf4" if "_NCProperties" in handle.attrs else ("cgns" if "CGNSLibraryVersion" in handle else "hdf5")
    box = Container(kind, path, attrs=attrs)
    box._closers.append(handle.close)
    skipped = 0

    def visit(name, obj):
        nonlocal skipped
        if not isinstance(obj, h5py.Dataset):
            return
        dtype = obj.dtype
        ds_attrs = {k: _plain(v) for k, v in obj.attrs.items() if k not in ("DIMENSION_LIST", "REFERENCE_LIST", "_Netcdf4Dimid")}
        if dtype.kind in "biufc":
            def read(a, b, ds=obj):
                return ds[()] if ds.ndim == 0 else ds[a:b]
            box.arrays[name] = ArrayRef(name, obj.shape, str(dtype), read, ds_attrs)
        else:
            skipped += 1
            box.arrays[name] = ArrayRef(name, obj.shape, str(dtype) if dtype.names is None else "compound", None, ds_attrs)
    handle.visititems(visit)
    if skipped:
        box.info["non_numeric_datasets"] = skipped
    return box


def _open_netcdf3(path: str) -> Container:
    try:
        from scipy.io import netcdf_file
    except ImportError:
        raise MissingExtra("scipy", "sci", "classic NetCDF files") from None
    nc = netcdf_file(path, mmap=False)
    box = Container("netcdf3", path, attrs=_plain(dict(getattr(nc, "_attributes", {}))))
    box._closers.append(nc.close)
    for name, var in nc.variables.items():
        data = var.data
        attrs = {k: _plain(v) for k, v in getattr(var, "_attributes", {}).items()}
        box.arrays[name] = ArrayRef(name, data.shape, str(data.dtype.newbyteorder("=")),
                                    lambda a, b, d=data: d[a:b] if d.ndim else d, attrs)
    return box


# --- FITS ---------------------------------------------------------------------------------

def _open_fits(path: str) -> Container:
    try:
        from astropy.io import fits
    except ImportError:
        raise MissingExtra("astropy", "sci", "FITS files") from None
    hdul = fits.open(path, memmap=True)
    box = Container("fits", path)
    box._closers.append(hdul.close)
    for index, hdu in enumerate(hdul):
        if hdu.data is None:
            continue
        label = f"{index}:{hdu.name}"
        header = {k: _plain(v) for k, v in list(hdu.header.items())[:40] if k and k not in ("COMMENT", "HISTORY")}
        data = hdu.data
        if getattr(data, "dtype", None) is not None and data.dtype.names:
            for column in data.dtype.names:
                col = data[column]
                if col.dtype.kind in "biufc":
                    box.arrays[f"{label}/{column}"] = ArrayRef(f"{label}/{column}", col.shape, str(col.dtype), lambda a, b, c=col: c[a:b])
        elif data.dtype.kind in "biufc":
            box.arrays[label] = ArrayRef(label, data.shape, str(data.dtype.newbyteorder("=")),
                                         lambda a, b, d=data: d[a:b] if d.ndim else d, header)
    return box


# --- meshes (VTK/VTU/STL/MSH/XDMF/...) -----------------------------------------------------

def _open_mesh(path: str) -> Container:
    try:
        import meshio
    except ImportError:
        raise MissingExtra("meshio", "sci", "mesh files") from None
    mesh = meshio.read(path)
    box = Container("mesh", path, info={"cell_types": [c.type for c in mesh.cells]})

    def add(name, array):
        np = _numpy()
        array = np.asarray(array)
        if array.dtype.kind in "biufc":
            box.arrays[name] = ArrayRef(name, array.shape, str(array.dtype), lambda a, b, d=array: d[a:b] if d.ndim else d)
    add("points", mesh.points)
    for block in mesh.cells:
        add(f"cells/{block.type}", block.data)
    for key, value in mesh.point_data.items():
        add(f"point_data/{key}", value)
    for key, blocks in mesh.cell_data.items():
        for block, data in zip(mesh.cells, blocks):
            add(f"cell_data/{key}/{block.type}", data)
    return box


# --- columnar tables (parquet / arrow / csv) -------------------------------------------------

def _table_container(kind: str, path: str, table_fn: Callable[[list[str] | None], Any], schema, num_rows: int,
                     attrs: dict | None = None) -> Container:
    import pyarrow as pa

    np = _numpy()
    box = Container(kind, path, attrs=attrs or {}, info={"rows": num_rows, "columns": len(schema.names)})
    for field_ in schema:
        t = field_.type
        numeric = pa.types.is_integer(t) or pa.types.is_floating(t) or pa.types.is_boolean(t)
        dtype = str(np.dtype({"double": "float64", "float": "float32", "halffloat": "float16"}.get(str(t), str(t))) if numeric else str(t))
        if not numeric:
            box.arrays[field_.name] = ArrayRef(field_.name, (num_rows,), dtype, None)
            continue
        cache: dict = {}

        def read(a, b, name=field_.name, cache=cache):
            if "a" not in cache:
                cache["a"] = table_fn([name]).column(0).to_numpy(zero_copy_only=False)
            return cache["a"][a:b]
        box.arrays[field_.name] = ArrayRef(field_.name, (num_rows,), dtype, read)
    return box


def _open_parquet(path: str) -> Container:
    try:
        import pyarrow.parquet as pq
    except ImportError:
        raise MissingExtra("pyarrow", "sci", "parquet files") from None
    pf = pq.ParquetFile(path)
    meta = {k.decode(): v.decode(errors="replace")[:200] for k, v in (pf.schema_arrow.metadata or {}).items() if k != b"pandas"}
    box = _table_container("parquet", path, lambda cols: pf.read(columns=cols), pf.schema_arrow, pf.metadata.num_rows, meta)
    box.info["row_groups"] = pf.num_row_groups
    return box


def _open_arrow(path: str) -> Container:
    try:
        import pyarrow.feather as feather
    except ImportError:
        raise MissingExtra("pyarrow", "sci", "arrow/feather files") from None
    table = feather.read_table(path, memory_map=True)
    return _table_container("arrow", path, lambda cols: table.select(cols) if cols else table, table.schema, table.num_rows)


def _open_csv(path: str) -> Container:
    try:
        import pyarrow.csv as pacsv
    except ImportError:
        raise MissingExtra("pyarrow", "sci", "CSV files") from None
    table = pacsv.read_csv(path)
    return _table_container("csv", path, lambda cols: table.select(cols) if cols else table, table.schema, table.num_rows)


# --- torch checkpoints -----------------------------------------------------------------------

def _open_torch(path: str) -> Container:
    try:
        import torch
    except ImportError:
        raise MissingExtra("torch", "pytorch", "PyTorch checkpoints") from None
    try:
        obj = torch.load(path, map_location="cpu", weights_only=True, mmap=True)
    except (RuntimeError, TypeError, ValueError):
        try:
            obj = torch.load(path, map_location="cpu", weights_only=True)
        except Exception as error:  # an unsafe pickle (weights_only refuses it) or a corrupt file
            raise SciError(f"{path}: cannot load safely as tensors ({str(error)[:160]})") from None
    box = Container("torch", path)

    def walk(prefix: str, value):
        if isinstance(value, torch.Tensor):
            name = prefix or "tensor"
            dtype = str(value.dtype).replace("torch.", "")

            def read(a, b, t=value):
                part = t[a:b] if t.ndim else t
                return part.float().numpy() if part.dtype in (torch.bfloat16,) else part.detach().numpy()
            box.arrays[name] = ArrayRef(name, tuple(value.shape), dtype, read if value.dtype != torch.complex32 else None)
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(f"{prefix}.{key}" if prefix else str(key), item)
        elif isinstance(value, (list, tuple)) and any(isinstance(i, (torch.Tensor, dict)) for i in value):
            for index, item in enumerate(value):
                walk(f"{prefix}.{index}" if prefix else str(index), item)
        elif isinstance(value, (int, float, str, bool)):
            box.attrs[prefix or "value"] = value
    walk("", obj)
    return box


def _open_notebook(path: str) -> Container:
    from .notebook import read_cells

    cells = read_cells(path)
    kinds: dict[str, int] = {}
    for cell in cells:
        kinds[cell["type"]] = kinds.get(cell["type"], 0) + 1
    return Container("notebook", path, info={"cells": len(cells), "by_type": kinds})


_READERS = {
    "safetensors": _open_safetensors, "npy": _open_npy, "npz": _open_npz, "hdf5": _open_hdf5,
    "netcdf3": _open_netcdf3, "fits": _open_fits, "mesh": _open_mesh, "parquet": _open_parquet,
    "arrow": _open_arrow, "csv": _open_csv, "torch": _open_torch, "notebook": _open_notebook,
}


def open_container(path: str | Path, kind: str | None = None) -> Container:
    """Opens `path` with the reader for its format. Raises `SciError` for an unknown or unreadable file."""
    path = str(path)
    kind = kind or detect(path)
    if kind is None:
        raise SciError(f"{os.path.basename(path)}: no reader for this file type")
    if not os.path.isfile(path):
        raise SciError(f"{path}: no such file")
    noise = io.StringIO()
    try:
        # meshio's OFF reader prints its error and calls sys.exit(1); that must neither end the process nor reach stdout.
        with contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
            return _READERS[kind](path)
    except SciError:
        raise
    except ImportError as error:
        raise SciError(f"{path}: a library needed for {kind} files could not be imported ({error})") from None
    except (Exception, SystemExit) as error:
        detail = str(error) if isinstance(error, Exception) else " ".join(noise.getvalue().split())
        raise SciError(f"{path}: cannot read as {kind} ({type(error).__name__}: {detail[:160]})") from None
