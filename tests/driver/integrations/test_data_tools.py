"""Every example of docs/driver/integrations/data-tools.md, run against a folder like a mounted version."""
from __future__ import annotations

import importlib.util
import os

import re
import tempfile
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[3] / "docs" / "driver" / "integrations" / "data-tools.md"
EXAMPLES = re.findall(r"<!-- needs: ([^>]+?) -->.*?```python\n(.*?)```", PAGE.read_text(encoding="utf-8"), re.S)


def test_every_example_is_listed_for_a_library():
    assert len(EXAMPLES) == PAGE.read_text(encoding="utf-8").count("```python")


def _installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:  # the parent package of a dotted name is missing
        return False


def _files(folder: Path, needs: list[str]) -> None:
    folder.mkdir()
    if set(needs) & {"pandas", "polars", "duckdb", "pyarrow", "dask", "ray.data", "datasets"}:
        import pyarrow as pa
        import pyarrow.parquet as pq

        pq.write_table(pa.table({"label": [0, 1, 0, 1], "value": [1, 2, 3, 4]}), folder / "data.parquet")
    if "safetensors" in needs:
        import numpy as np
        from safetensors.numpy import save_file

        save_file({"w": np.ones((2, 2), dtype="float32")}, folder / "weights.safetensors")
    if "transformers" in needs:
        import transformers

        config = transformers.GPT2Config(vocab_size=8, n_positions=8, n_embd=4, n_layer=1, n_head=1)
        transformers.GPT2LMHeadModel(config).save_pretrained(folder / "model")


@pytest.mark.parametrize("needs, code", EXAMPLES, ids=[needs for needs, _ in EXAMPLES])
def test_example(needs, code, tmp_path, monkeypatch):
    compiled = compile(code, str(PAGE), "exec")
    libraries = [name.strip() for name in needs.split(",")]
    missing = [name for name in libraries if not _installed(name)]
    if missing:
        pytest.skip(f"not installed here: {', '.join(missing)}")
    if libraries == ["vllm"]:
        pytest.skip("needs a graphics card; the syntax is checked above")
    if "duckdb" in libraries or "polars" in libraries:
        pytest.importorskip("pyarrow")
    monkeypatch.chdir(tmp_path)
    # `datasets` puts the whole source path into its file names: a short cache folder keeps Windows under its limit
    monkeypatch.setenv("HF_HOME", tempfile.mkdtemp(prefix="hf"))
    monkeypatch.setenv("HF_DATASETS_CACHE", os.environ["HF_HOME"])
    _files(tmp_path / "m", libraries)
    try:
        exec(compiled, {"__name__": "example"})
    finally:
        if "ray.data" in libraries:
            import ray

            ray.shutdown()
