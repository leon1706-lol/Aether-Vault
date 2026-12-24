"""python process_data.py av://PROJECT@REF/FOLDER COLUMN

Sums one column over every CSV file of a version, reading through fsspec: no download of the whole version, no mount."""
from __future__ import annotations

import sys

import fsspec
import pandas


def main(url: str, column: str) -> float:
    fs = fsspec.filesystem("av")
    names = sorted(name for name in fs.find(url) if name.endswith(".csv"))
    total = float(sum(pandas.read_csv(f"av://{name}")[column].sum() for name in names))
    print(f"{column} over {len(names)} file(s): {total}")
    return total


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
