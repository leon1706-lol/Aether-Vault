# Streaming datasets

```python
from av_driver.data.dataset import open_dataset
for name, content in open_dataset("av://project@v1/images"):
    ...
```

Files of a folder, or samples of `.tar` shards, without unpacking to disk; the cache limit holds however large the data is.
The PyTorch datasets in `av_driver.integrations.torch` split the data between workers and ranks.
