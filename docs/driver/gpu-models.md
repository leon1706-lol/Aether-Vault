# Models on the GPU

```python
from av_driver.accel import loader
state = loader.load_safetensors("av://project@v1/model.safetensors", device="cuda:0")
```

A file of a mounted version or an `av://` address is verified before any of it is handed over. A kept model can switch to
another version loading only the tensors that differ (`av driver model switch SESSION --ref v2`), be saved as a commit while
training continues, and be shared read-only between programs of one user (Linux). A shared copy cannot be write-protected on
the card; it is checked instead.
