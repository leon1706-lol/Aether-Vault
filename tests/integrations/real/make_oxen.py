"""A repository written by the real `oxenai` package (read by test_adapter_oxen.py)."""
import pathlib
import sys

import oxen
from oxen.user import config_user

config_user("av test", "av@example.com")
root = pathlib.Path(sys.argv[1]).resolve()
(root / "data").mkdir(parents=True, exist_ok=True)
repo = oxen.Repo(str(root))
repo.init()
for name, text, message, branch in (("data/a.csv", "x,y\n1,2\n", "first", ""), ("b.txt", "b", "second", ""),
                                    ("c.txt", "c", "third", "side")):
    if branch:
        repo.checkout(branch, create=True)
    (root / name).write_text(text)
    repo.add(str(root / name))
    repo.commit(message)
