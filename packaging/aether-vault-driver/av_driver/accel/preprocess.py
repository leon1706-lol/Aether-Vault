"""Preparing data where it lies: type conversion, normalising, batching and your own function. Works on PyTorch tensors (their
own GPU operations) and on `DeviceTensor` (the Driver's kernels, no PyTorch needed)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from av_driver.accel import dlpack, twins
from av_driver.accel.loader import CONVERSIONS, TORCH_TYPES, _convert, _torch
from av_driver.data.safetensors import WIDTHS
from av_driver.errors import DriverError


def _like(tensor: dlpack.DeviceTensor, dtype: str, shape: tuple[int, ...]) -> dlpack.DeviceTensor:
    size = WIDTHS[dtype]
    for dim in shape:
        size *= dim
    return dlpack.DeviceTensor(tensor.session, tensor.session.alloc(size), dtype, shape, size)


def _elements(tensor: dlpack.DeviceTensor) -> int:
    return tensor.size // WIDTHS[tensor.dtype]


def convert(tensor: Any, dtype: str, scale: float | None = None) -> Any:
    """A new tensor of type `dtype`. INT8 needs a scale: int = round(value / scale), value = int * scale."""
    have = tensor.dtype if isinstance(tensor, dlpack.DeviceTensor) else _name_of(tensor)
    quantised = "I8" in (have, dtype) and have != dtype
    if quantised and not scale:
        raise DriverError("validation", "converting to or from INT8 needs a scale")
    if quantised and "F32" not in (have, dtype):
        raise DriverError("validation", f"converting {have} to {dtype} is not supported")
    if have != dtype and not quantised and (have, dtype) not in CONVERSIONS:
        raise DriverError("validation", f"converting {have} to {dtype} is not supported")
    if not isinstance(tensor, dlpack.DeviceTensor):
        torch = _torch()
        kind = getattr(torch, TORCH_TYPES[dtype])
        if quantised and dtype == "I8":
            return torch.nan_to_num(tensor / scale, nan=0.0, posinf=127, neginf=-128).round().clamp(-128, 127).to(kind)
        return tensor.to(kind) * scale if quantised else tensor.to(kind, copy=True)
    out = _like(tensor, dtype, tensor.shape)
    if _elements(tensor) == 0:
        return out
    if quantised:
        kernel = twins.F32_TO_I8 if dtype == "I8" else twins.I8_TO_F32
        tensor.session.run("av_convert", [("p", tensor.address), ("p", out.address), ("u64", _elements(tensor)), ("u32", kernel),
                                          ("f32", scale)], _elements(tensor))
    elif have == dtype:
        tensor.session.write(out.address, tensor.tobytes())
    else:
        _convert(tensor.session, tensor.address, out.address, _elements(tensor), CONVERSIONS[(have, dtype)])
    return out


def _name_of(tensor: Any) -> str:
    text = str(tensor.dtype).removeprefix("torch.")
    for name, torch_name in TORCH_TYPES.items():
        if torch_name == text:
            return name
    raise DriverError("validation", f"tensors of type {text} are not supported")


def normalize(tensor: Any, mean: float, std: float) -> Any:
    """(value - mean) / std of an F32 tensor, as a new tensor."""
    have = tensor.dtype if isinstance(tensor, dlpack.DeviceTensor) else _name_of(tensor)
    if have != "F32":
        raise DriverError("validation", f"normalising needs F32, not {have}")
    if not isinstance(tensor, dlpack.DeviceTensor):
        return (tensor - mean) / std
    out = _like(tensor, "F32", tensor.shape)
    if _elements(tensor):
        tensor.session.run("av_normalize", [("p", tensor.address), ("p", out.address), ("u64", _elements(tensor)), ("f32", mean),
                                            ("f32", std)], _elements(tensor))
    return out


def batch(tensors: Sequence[Any]) -> Any:
    """Equal tensors stacked along a new first dimension."""
    if not tensors:
        raise DriverError("validation", "a batch needs at least one tensor")
    first = tensors[0]
    if not isinstance(first, dlpack.DeviceTensor):
        return _torch().stack(list(tensors))
    if any((t.dtype, t.shape, t.session) != (first.dtype, first.shape, first.session) for t in tensors):
        raise DriverError("validation", "the tensors of a batch need one type, shape and device")
    out = _like(first, first.dtype, (len(tensors), *first.shape))
    for number, tensor in enumerate(tensors):
        first.session.write(out.address + number * first.size, tensor.tobytes())
    return out


def apply(tensors: Sequence[Any], function: Callable[..., Any]) -> Any:
    """Your own function on the card: it gets PyTorch tensors (DeviceTensors are handed over without a copy)."""
    torch = _torch()
    if torch is None:
        raise DriverError("driver_required", "your own GPU function needs PyTorch")
    return function(*(torch.from_dlpack(t) if isinstance(t, dlpack.DeviceTensor) else t for t in tensors))
