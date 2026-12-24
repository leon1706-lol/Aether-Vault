# Streaming datasets

```python
from av_driver.data.dataset import open_dataset
for name, content in open_dataset("av://project@v1/images"):
    ...
```

Files of a folder, or samples of `.tar` shards, without unpacking to disk; the cache limit holds however large the data is.
The PyTorch datasets in `av_driver.integrations.torch` split the data between workers and ranks.

Hugging Face `datasets` streams the same folders and shards, and hands the files or shards out to its own workers and ranks:

```python
from av_driver.integrations.huggingface import load_dataset

for sample in load_dataset("av://project@v1/shards"):
    ...
```
