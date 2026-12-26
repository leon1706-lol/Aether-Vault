"""PyTorch datasets over an `av://` address. Safe with DataLoader workers, also started with `spawn`: each worker opens the
same pinned commit for itself.

    loader = DataLoader(AvDataset("av://project@v1/images", decode=decode), batch_size=64, num_workers=4)
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import Any

from torch import Generator, randperm
from torch.utils.data import Dataset, IterableDataset, Sampler, get_worker_info

from av_driver.core import workloads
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


class PrefetchSampler(Sampler):  # type: ignore[misc, type-arg]
    """Wraps the order a loader will take, so the items `ahead` of it are fetched before they are asked for, shuffled or not.
    Without `sampler` it shuffles itself from `seed` (or the seed of the workload `name`), a new order every epoch.

        loader = DataLoader(dataset, sampler=PrefetchSampler(dataset, workload="train"), num_workers=4)
    """

    def __init__(self, dataset: AvDataset, sampler: Iterable[int] | None = None, *, ahead: int = 16, seed: int | None = None,
                 workload: str | None = None) -> None:
        if seed is None and workload is not None:
            seed = workloads.load().get(workload, {}).get("seed")
        self.dataset, self.sampler, self.ahead, self.seed, self.epoch = dataset, sampler, max(1, ahead), seed or 0, 0

    def __len__(self) -> int:
        return len(self.dataset) if self.sampler is None else len(self.sampler)  # type: ignore[arg-type]

    def set_epoch(self, epoch: int) -> None:
        self.epoch = epoch

    def __iter__(self) -> Iterator[int]:
        if self.sampler is None:
            generator = Generator()
            generator.manual_seed(self.seed + self.epoch)
            order = randperm(len(self.dataset), generator=generator).tolist()
        else:
            order = list(self.sampler)
        for start in range(0, len(order), self.ahead):
            self.dataset.files.prefetch(order[start + self.ahead:start + 2 * self.ahead] if start else order[:2 * self.ahead])
            yield from order[start:start + self.ahead]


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
