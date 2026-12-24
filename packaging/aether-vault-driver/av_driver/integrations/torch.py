"""PyTorch datasets over an `av://` address. Safe with DataLoader workers, also started with `spawn`: each worker opens the
same pinned commit for itself.

    loader = DataLoader(AvDataset("av://project@v1/images", decode=decode), batch_size=64, num_workers=4)
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from torch.utils.data import Dataset, IterableDataset, get_worker_info

from av_driver.data.dataset import Files, Shards, open_dataset, process_place


class AvDataset(Dataset):  # type: ignore[misc, type-arg]
    """Map style: one item per file, `decode(name, content)` if given. Shuffling and ranks are the sampler's job."""

    def __init__(self, url: str, *, repo: str | None = None, suffixes: tuple[str, ...] = (),
                 decode: Callable[[str, bytes], Any] | None = None) -> None:
        self.files, self.decode = Files(url, repo, suffixes), decode

    def __len__(self) -> int:
        return len(self.files)

    def __getitem__(self, index: int) -> Any:
        name, content = self.files[index]
        return (name, content) if self.decode is None else self.decode(name, content)


class AvIterableDataset(IterableDataset):  # type: ignore[misc, type-arg]
    """Iterable style, for folders and `.tar` shards: every item goes to exactly one worker of one rank."""

    def __init__(self, url: str, *, repo: str | None = None, suffixes: tuple[str, ...] = (),
                 decode: Callable[[Any], Any] | None = None) -> None:
        self.source: Files | Shards = open_dataset(url, repo=repo, suffixes=suffixes)
        self.decode = decode

    def __iter__(self) -> Iterator[Any]:
        info = get_worker_info()
        worker, workers = (0, 1) if info is None else (info.id, info.num_workers)
        for item in self.source.iterate(*process_place(), worker, workers):
            yield item if self.decode is None else self.decode(item)
