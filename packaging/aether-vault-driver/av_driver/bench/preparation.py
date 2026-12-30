"""Preparing batches on the card against on the processor, and `DeviceLoader` against a plain `DataLoader`.

    python -m av_driver.bench.preparation --device cuda:0 --runs 10"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from collections.abc import Callable
from typing import Any

from av_driver.accel import preprocess
from av_driver.accel.loader import DeviceLoader, _torch

MEAN, STD = 127.5, 58.0


def _timed(runs: int, work: Callable[[], Any], wait: Callable[[], None]) -> float:
    """Median seconds of `work`, after one run that is not counted."""
    taken = []
    for run in range(runs + 1):
        wait()
        started = time.perf_counter()
        work()
        wait()
        if run:
            taken.append(time.perf_counter() - started)
    return statistics.median(taken)


def measure(device: str, *, runs: int = 10, batches: int = 40, batch: int = 64, side: int = 224) -> dict[str, float]:
    """Images per second for each way of doing the same work: 16-bit images to normalised 32-bit on `device`, then one
    convolution over the batch, so that loading and computing can overlap."""
    torch = _torch()
    on_card = device.startswith("cuda")
    wait = torch.cuda.synchronize if on_card else (lambda: None)
    images = torch.randint(0, 256, (batch, 3, side, side)).to(torch.float16)
    weight = torch.ones((16, 3, 3, 3), device=device)

    def compute(ready: Any) -> None:
        torch.nn.functional.conv2d(ready, weight, stride=2)

    def on_processor() -> None:
        for _ in range(batches):
            compute(((images.float() - MEAN) / STD).to(device))

    def on_device() -> None:
        for _ in range(batches):
            compute(preprocess.normalize(preprocess.convert(images.to(device), "F32"), MEAN, STD))

    items = [images] * batches

    def data_loader() -> None:
        for item in torch.utils.data.DataLoader(items, batch_size=None, pin_memory=on_card):
            compute(preprocess.normalize(preprocess.convert(item.to(device, non_blocking=True), "F32"), MEAN, STD))

    def device_loader() -> None:
        for item in DeviceLoader(items, device=device, prefetch=2):
            compute(preprocess.normalize(preprocess.convert(item, "F32"), MEAN, STD))

    ways = {"prepared on the processor": on_processor, "prepared on the device": on_device,
            "DataLoader, prepared on the device": data_loader, "DeviceLoader, prepared on the device": device_loader}
    return {name: batches * batch / _timed(runs, work, wait) for name, work in ways.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preparing batches on the card against on the processor.")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--batches", type=int, default=40)
    parser.add_argument("--batch", type=int, default=64)
    parser.add_argument("--side", type=int, default=224)
    args = parser.parse_args(argv)
    result = measure(args.device, runs=args.runs, batches=args.batches, batch=args.batch, side=args.side)
    print(json.dumps({"device": args.device, "images_per_second": {k: round(v) for k, v in result.items()}}))
    return 0


if __name__ == "__main__":  # pragma: no cover - script entry
    raise SystemExit(main())
