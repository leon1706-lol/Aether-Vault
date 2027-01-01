"""Statistics and element-wise comparison of `ArrayRef`s, streamed in row slices so a file larger
than RAM is handled in bounded memory. `compare` can run its element-wise work on CUDA."""
from __future__ import annotations

import math
from typing import Any

from .formats import ArrayRef, SciError, _numpy

CHUNK_BYTES = 64 << 20


def _num(x: Any) -> float | None:
    """A JSON-safe float: None for nan/inf."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _rows_per_chunk(ref: ArrayRef, chunk_bytes: int) -> int:
    row_bytes = max(1, (math.prod(ref.shape[1:]) if len(ref.shape) > 1 else 1) * max(1, ref.itemsize))
    return max(1, chunk_bytes // row_bytes)


def _slices(ref: ArrayRef, chunk_bytes: int):
    if not ref.shape:
        yield 0, None
        return
    step = _rows_per_chunk(ref, chunk_bytes)
    for start in range(0, ref.shape[0], step):
        yield start, min(start + step, ref.shape[0])


def _as_float(np, chunk):
    if chunk.dtype.kind == "c":
        return np.abs(chunk).astype("float64")
    return chunk.astype("float64", copy=False)


def describe(ref: ArrayRef, *, stats: bool = True, chunk_bytes: int = CHUNK_BYTES) -> dict:
    """Shape, dtype, units and (when readable) min/max/mean/std with nan/inf counts."""
    out: dict = {"name": ref.name, "shape": list(ref.shape), "dtype": ref.dtype, "size": ref.size,
                 "units": ref.units, "readable": ref.readable}
    if not (stats and ref.readable and ref.size):
        return out
    np = _numpy()
    n = 0
    mean = m2 = 0.0
    lo, hi = math.inf, -math.inf
    nans = infs = 0
    for a, b in _slices(ref, chunk_bytes):
        x = _as_float(np, np.asarray(ref.read(a, b))).ravel()
        isn, isi = np.isnan(x), np.isinf(x)
        nans += int(isn.sum())
        infs += int(isi.sum())
        good = x[~(isn | isi)]
        if good.size == 0:
            continue
        lo, hi = min(lo, float(good.min())), max(hi, float(good.max()))
        k, cm = good.size, float(good.mean())
        cm2 = float(((good - cm) ** 2).sum())
        delta = cm - mean
        total = n + k
        mean += delta * k / total
        m2 += cm2 + delta * delta * n * k / total
        n = total
    out.update(nan=nans, inf=infs, finite=n)
    if n:
        out.update(min=_num(lo), max=_num(hi), mean=_num(mean), std=_num(math.sqrt(m2 / n)))
    return out


def _chunk_stats_numpy(a, b, rtol: float, atol: float) -> dict:
    np = _numpy()
    x, y = _as_float(np, np.asarray(a)), _as_float(np, np.asarray(b))
    nan_x, nan_y = np.isnan(x), np.isnan(y)
    both_nan = nan_x & nan_y
    mismatch = nan_x ^ nan_y
    diff = np.abs(x - y)
    diff = np.where(both_nan, 0.0, diff)
    diff = np.where(mismatch, np.inf, diff)
    scale = np.maximum(np.abs(x), np.abs(y))
    with np.errstate(divide="ignore", invalid="ignore"):
        rel = np.where(scale > 0, diff / scale, 0.0)
    ok = (diff <= atol + rtol * np.abs(y)) | both_nan
    finite = np.isfinite(diff)
    return {"max_abs": float(diff.max()) if diff.size else 0.0, "max_rel": float(np.nanmax(rel)) if rel.size else 0.0,
            "sq_diff": float(np.where(finite, diff, 0.0).__pow__(2).sum()),
            "sq_ref": float(np.where(np.isfinite(y), y, 0.0).__pow__(2).sum()),
            "changed": int(((x != y) & ~both_nan).sum()), "close": int(ok.sum()), "n": int(x.size),
            "nan_mismatch": int(mismatch.sum())}


def _chunk_stats_cuda(a, b, rtol: float, atol: float) -> dict:
    import torch

    def lift(v):
        t = torch.from_numpy(_numpy().ascontiguousarray(v)).to("cuda")
        return t.abs().double() if t.is_complex() else t.double()
    x, y = lift(a), lift(b)
    nan_x, nan_y = torch.isnan(x), torch.isnan(y)
    both_nan = nan_x & nan_y
    mismatch = nan_x ^ nan_y
    diff = torch.where(both_nan, torch.zeros_like(x), (x - y).abs())
    diff = torch.where(mismatch, torch.full_like(x, float("inf")), diff)
    scale = torch.maximum(x.abs(), y.abs())
    rel = torch.where(scale > 0, diff / scale.clamp_min(1e-300), torch.zeros_like(x))
    ok = (diff <= atol + rtol * y.abs()) | both_nan
    finite = torch.isfinite(diff)
    nonempty = x.numel() > 0
    return {"max_abs": float(diff.max()) if nonempty else 0.0, "max_rel": float(rel.max()) if nonempty else 0.0,
            "sq_diff": float(torch.where(finite, diff, torch.zeros_like(diff)).pow(2).sum()),
            "sq_ref": float(torch.where(torch.isfinite(y), y, torch.zeros_like(y)).pow(2).sum()),
            "changed": int(((x != y) & ~both_nan).sum()), "close": int(ok.sum()), "n": int(x.numel()),
            "nan_mismatch": int(mismatch.sum())}


def _wrap(value, name: str) -> ArrayRef:
    if isinstance(value, ArrayRef):
        return value
    np = _numpy()
    arr = np.asarray(value)
    return ArrayRef(name, arr.shape, str(arr.dtype), lambda a, b, d=arr: d[a:b] if d.ndim else d)


def compare(a, b, *, rtol: float = 1e-6, atol: float = 0.0, device: str = "cpu",
            chunk_bytes: int = CHUNK_BYTES) -> dict:
    """Element-wise comparison of `a` (new) against `b` (reference), as plain data:
    same_shape, max_abs, max_rel, rel_l2, frac_changed, allclose, nan_mismatch. `allclose` is
    |a-b| <= atol + rtol*|b| everywhere (both-NaN positions count as equal). Different shapes
    are reported, not compared. NaN-vs-number positions count as infinitely far apart."""
    ra, rb = _wrap(a, "a"), _wrap(b, "b")
    out = {"shape_a": list(ra.shape), "shape_b": list(rb.shape), "dtype_a": ra.dtype, "dtype_b": rb.dtype,
           "same_shape": ra.shape == rb.shape, "device": device}
    if not ra.readable or not rb.readable:
        raise SciError(f"cannot compare {ra.name}: dtype {ra.dtype if not ra.readable else rb.dtype} is not numeric")
    if not out["same_shape"]:
        return {**out, "allclose": False, "max_abs": None, "max_rel": None, "rel_l2": None, "frac_changed": None, "nan_mismatch": None}
    step = _wrap_step(ra, chunk_bytes)
    kernel = _chunk_stats_cuda if device == "cuda" else _chunk_stats_numpy
    tot = {"max_abs": 0.0, "max_rel": 0.0, "sq_diff": 0.0, "sq_ref": 0.0, "changed": 0, "close": 0, "n": 0, "nan_mismatch": 0}
    for start, stop in step:
        s = kernel(ra.read(start, stop), rb.read(start, stop), rtol, atol)
        tot["max_abs"], tot["max_rel"] = max(tot["max_abs"], s["max_abs"]), max(tot["max_rel"], s["max_rel"])
        for key in ("sq_diff", "sq_ref", "changed", "close", "n", "nan_mismatch"):
            tot[key] += s[key]
    n = tot["n"]
    norm_diff, norm_ref = math.sqrt(tot["sq_diff"]), math.sqrt(tot["sq_ref"])
    rel_l2 = (norm_diff / norm_ref) if norm_ref > 0 else (0.0 if norm_diff == 0 else math.inf)
    out.update(l2_diff=norm_diff, l2_ref=norm_ref, allclose=tot["close"] == n, max_abs=_num(tot["max_abs"]), max_rel=_num(tot["max_rel"]),
               rel_l2=_num(rel_l2), frac_changed=(tot["changed"] / n) if n else 0.0, nan_mismatch=tot["nan_mismatch"], elements=n)
    return out


def _wrap_step(ref: ArrayRef, chunk_bytes: int):
    return list(_slices(ref, chunk_bytes))
