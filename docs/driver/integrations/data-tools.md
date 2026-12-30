# Data tools

A mounted version is a folder, so data tools read it like any other. Mount first:

```bash
av fs mount ./m --repo ./project --ref main
av fs mount ./m --source hf://datasets/org/name@main     # or another tool's data, without importing it
```

Only the parts that are read are downloaded. Columnar formats such as Parquet read single columns.
Every example below runs in our tests against a folder with these files.

<!-- needs: pandas -->
## pandas

```python
import pandas as pd

frame = pd.read_parquet("m/data.parquet", columns=["label"])
assert len(frame) == 4
```

<!-- needs: polars -->
## Polars

```python
import polars as pl

rows = pl.scan_parquet("m/data.parquet").filter(pl.col("label") == 1).collect()
assert rows.height == 2
```

<!-- needs: duckdb -->
## DuckDB

```python
import duckdb

total = duckdb.sql("SELECT sum(value) FROM read_parquet('m/data.parquet')").fetchall()[0][0]
assert total == 10
```

<!-- needs: pyarrow -->
## PyArrow

```python
import pyarrow.parquet as pq

table = pq.read_table("m/data.parquet", memory_map=True)
assert table.num_rows == 4
```

<!-- needs: dask -->
## Dask

```python
import dask.dataframe as dd

assert dd.read_parquet("m/data.parquet")["value"].sum().compute() == 10
```

<!-- needs: ray.data -->
## Ray Data

```python
import ray

assert ray.data.read_parquet("m/data.parquet").count() == 4
```

<!-- needs: datasets -->
## Hugging Face `datasets`

```python
from datasets import load_dataset

data = load_dataset("parquet", data_files="m/data.parquet", split="train")
assert data.num_rows == 4
```

<!-- needs: jax, safetensors -->
## JAX reading tensors

```python
import jax.numpy as jnp
from safetensors import safe_open

with safe_open("m/weights.safetensors", framework="numpy") as tensors:
    weights = jnp.asarray(tensors.get_tensor("w"))
assert weights.shape == (2, 2)
```

<!-- needs: transformers, torch -->
## Transformers

```python
from transformers import AutoModelForCausalLM

model = AutoModelForCausalLM.from_pretrained("m/model", local_files_only=True)
assert model.config.n_layer == 1
```

<!-- needs: vllm -->
## vLLM

vLLM needs a graphics card, so our tests only check this example's syntax.

```python
from vllm import LLM

llm = LLM(model="m/model")
```

Start long jobs with `--guarantee offline` or `complete` when the computer may lose its connection; see
[mounts](../filesystem/mounts.md). PyTorch, TensorFlow and fsspec also have [direct adapters](python.md).
