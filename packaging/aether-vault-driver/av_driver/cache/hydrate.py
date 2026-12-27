"""A local repository that lacks an object (a lazy clone, a damaged store) gets it from its registry into its own
`.av/objects`, like `av fetch`, so the repository stays usable without the Driver."""
from __future__ import annotations

from collections.abc import Iterator

from av_sdk.storage import CancelToken, LocalObjects, ObjectSource, RemoteRepository, Repository


class HydratingObjects(LocalObjects):
    """The object store of `repository`, asked first; the registry only for what is not there. `repair_object` verifies what it
    fetched and leaves a sound object alone. Without a registry the read fails as for any missing object."""

    def __init__(self, repository: Repository) -> None:
        super().__init__(repository.root)
        self.repository = repository

    def read(self, digest: str, start: int = 0, end: int | None = None, cancel: CancelToken | None = None) -> Iterator[bytes]:
        if not self.has(digest):
            self.repository.repair_object(digest)
        yield from super().read(digest, start, end, cancel)


def source_of(repository: Repository | RemoteRepository, network: bool = True) -> ObjectSource:
    """Where `repository`'s objects are read from. `network=False`: only what is already on this computer. With the peer
    module on, paired computers are asked before the registry."""
    if not network:
        return repository.objects
    from av_driver.peer import source

    found: ObjectSource = HydratingObjects(repository) if isinstance(repository, Repository) else repository.objects
    return source.Neighbourly(found, repository.project_id) if source.active() else found
