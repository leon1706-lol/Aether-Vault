# Models on the GPU

```python
from av_driver.accel import loader
state = loader.load_safetensors("av://project@v1/model.safetensors", device="cuda:0")
```

A file of a mounted version or an `av://` address is verified before any of it is handed over. A kept model can switch to
another version loading only the tensors that differ (`av driver model switch SESSION --ref v2`), be saved as a commit while
training continues, and be shared read-only between programs of one user where the graphics driver allows it: it works with an RTX 5080 on Windows and on Linux, not inside WSL, where each program keeps its own copy. A shared copy cannot be write-protected on
the card; it is checked instead.
