"""python training_loop.py av://PROJECT@REF/FOLDER [BATCH]

Every file of the folder is one sample. Under torchrun or Accelerate each rank reads its own share; the next batch is
downloaded while this one is worked on, and nothing is unpacked to disk."""
from __future__ import annotations

import hashlib
import sys

from av_driver.data.dataset import open_dataset, process_place, share


def main(url: str, batch: int = 8) -> str:
    seen = hashlib.sha256()
    with open_dataset(url) as data:
        mine = list(share(len(data), *process_place(), 0, 1))
        for start in range(0, len(mine), batch):
            data.prefetch(mine[start + batch:start + 2 * batch])
            for index in mine[start:start + batch]:
                name, content = data[index]
                seen.update(name.encode() + content)  # a real loop trains here
        print(f"{len(mine)} samples from {data.url}")
    return seen.hexdigest()


if __name__ == "__main__":
    main(sys.argv[1], *map(int, sys.argv[2:3]))
