"""Keep every version of a dataset folder."""
from pathlib import Path

from _common import av, workdir

workdir()
av("init", "--yes")
Path("data").mkdir(exist_ok=True)
Path("data/train.csv").write_text("id,label\n1,cat\n2,dog\n", encoding="utf-8")
av("add", "data")
av("commit", "-m", "first 2 rows")
Path("data/train.csv").write_text("id,label\n1,cat\n2,dog\n3,cat\n", encoding="utf-8")
Path("data/test.csv").write_text("id,label\n4,dog\n", encoding="utf-8")
av("status")
av("add", "data")
av("commit", "-m", "one more row and a test split")
av("ls-files")
