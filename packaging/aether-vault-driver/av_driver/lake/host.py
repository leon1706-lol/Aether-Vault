"""The mount of a data source: read-only from the listing on disk, or editable as an overlay over it."""
from __future__ import annotations

from typing import Any

from av_driver.errors import DriverError
from av_driver.fs.host import MountHost
from av_driver.fs.overlay import Overlay
from av_driver.lake import NOTE
from av_driver.lake.blocks import Blocks
from av_driver.lake.listing import ListingTree, version_of
from av_sdk.storage import FileEntry, Snapshot


class SourceReads:
    """What differs from a repository mount: where bytes come from, and what is said about them."""

    blocks: Blocks
    url: str
    served: int

    def _read(self, entry: FileEntry, offset: int, length: int) -> bytes:
        data = self.blocks.read(entry.path, version_of(entry), entry.size, offset, length)
        self.served += len(data)
        return data

    def provenance_of(self, ino: int) -> dict[str, Any]:
        node = self.node(ino)  # type: ignore[attr-defined]
        if node is None or node.entry is None:
            raise DriverError("not_found", "not a file of this source")
        version = version_of(node.entry)
        return {"source": self.url, "path": node.entry.path, "version": version, "size": node.entry.size,
                "sha256": self.blocks.recorded(node.entry.path, version), "note": NOTE}


class LakeHost(SourceReads, MountHost):
    def __init__(self, url: str, blocks: Blocks, listing: ListingTree) -> None:
        super().__init__(Snapshot("", url, listing.timestamp, {}, verified=False), None)  # type: ignore[arg-type]
        self.url, self.blocks = url, blocks
        self.tree = listing  # type: ignore[assignment]

    def total_size(self) -> int:
        return self.tree.total_size()  # type: ignore[attr-defined,no-any-return]


class LakeOverlay(SourceReads, Overlay):
    def __init__(self, url: str, blocks: Blocks, snapshot: Snapshot, root: Any) -> None:
        self.url, self.blocks = url, blocks
        super().__init__(snapshot, None, root, adopt=True)
