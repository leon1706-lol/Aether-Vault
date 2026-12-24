# Python

```python
from av_driver import Driver, Mount

with Driver.open() as driver:
    mounted = driver.fs.mount(Mount(repo="./models", ref="main", mode="read-only", path="./m"))
```

`av_driver.api` has the same operations as functions returning the command line's JSON, `av_driver.aio.Driver` the asyncio
form. Adapters: `av_driver.integrations.torch`, `.tensorflow`, `.fsspec` (pandas, Dask, PyArrow and `datasets` read `av://`
without a mount). Examples: `examples/driver/`. A small C API with a C++ wrapper is in `native/include/`.
