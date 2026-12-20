"""A safetensors checkpoint: only the layers that changed are new."""
from _common import av, safetensors, workdir

workdir()
# Layer splitting starts at the large-file threshold; 0 makes this small example use it.
av("init", "--yes")
av("config", "0")
safetensors("model.safetensors")
av("add", "model.safetensors")
av("commit", "-m", "epoch 1")
safetensors("model.safetensors", changed=1)
av("add", "model.safetensors")
av("diff", "--staged")
av("commit", "-m", "epoch 2")
