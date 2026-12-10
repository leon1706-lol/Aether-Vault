# requirements/

Pinned tool sets that are not part of the product's own `[project.optional-dependencies]`.

| File | Used by | Install |
|---|---|---|
| `docs.txt` | the MkDocs site (`scripts/build_docs.py`, `mkdocs build --strict`, `pages.yml`) | `pip install -r requirements/docs.txt` |
| `fuzz.txt` | the Atheris fuzz targets in `fuzz/` (`fuzz.yml`, Linux + clang) | `pip install -r requirements/fuzz.txt` |
