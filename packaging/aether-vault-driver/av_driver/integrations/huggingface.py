"""Hugging Face `datasets`, streaming, over an `av://` folder or its `.tar` shards. Nothing is unpacked to disk, and
`datasets` splits the work between its loader workers and ranks.

    data = load_dataset("av://project@v1/shards")
    for sample in data.shuffle(buffer_size=1000): ...

A single table (CSV, JSON lines, Parquet) needs no adapter: give `datasets.load_dataset` the address as `data_files`.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any

import datasets

from av_driver.data.dataset import Shards, open_dataset
from av_driver.errors import DriverError


def _rows(url: str, repo: str | None, suffixes: tuple[str, ...], items: list[int]) -> Iterator[dict[str, Any]]:
    with open_dataset(url, repo=repo, suffixes=suffixes) as source:
        for index in items:
            if isinstance(source, Shards):
                yield from source.samples(index)
            else:
                name, content = source[index]
                yield {"path": name, "bytes": content}


def load_dataset(url: str, *, repo: str | None = None, suffixes: Iterable[str] = ()) -> Any:
    """An `IterableDataset`: one row {"path", "bytes"} per file, or one row per sample when the folder holds `.tar` shards."""
    with open_dataset(url, repo=repo, suffixes=suffixes) as source:
        pinned, count = source.url, len(source.names)
    if not count:
        raise DriverError("not_found", f"there are no files to read at '{url}'")
    # `datasets` treats every list here as the shards to hand out, so only `items` may be one.
    given = {"url": pinned, "repo": repo, "suffixes": tuple(suffixes), "items": list(range(count))}
    return datasets.IterableDataset.from_generator(_rows, gen_kwargs=given)
