# Python

Tools that read files need no adapter at all: see [data tools](data-tools.md).

```python
from av_driver import Driver, Mount

with Driver.open() as driver:
    mounted = driver.fs.mount(Mount(repo="./models", ref="main", mode="read-only", path="./m"))
```

`av_driver.api` has the same operations as functions returning the command line's JSON, `av_driver.aio.Driver` the asyncio
form. Adapters: `av_driver.integrations.torch`, `.tensorflow`, `.fsspec` (pandas, Dask, PyArrow and `datasets` read `av://`
without a mount). Examples: `examples/driver/`. A small C API with a C++ wrapper is in `native/include/`.

## Reading into your own memory

For large reads, give the Driver the memory to write into: no new object is made for each read, which is most of what a read of
a megabyte costs.

```python
with Driver.open() as driver, driver.address("av://my-project@main/data/blob.bin") as opened:
    buffer = bytearray(1 << 20)
    got = opened.version.read_into(opened.entry, 0, buffer)          # fewer than the buffer holds only at the end
    opened.version.read_many(opened.entry, [(0, bytearray(100)), (4096, bytearray(100))])
```

Data from another tool can be opened as a folder first and migrated later: see [data folders](../data-folders.md) and
[your first migration](../../integrations/migrate.md).
