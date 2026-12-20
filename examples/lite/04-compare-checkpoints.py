"""What changed between two checkpoints."""
from _common import av, av_json, safetensors, workdir

workdir()
av("init", "--yes")
av("config", "0")
safetensors("model.safetensors")
av("add", "model.safetensors")
av("commit", "-m", "before")
safetensors("model.safetensors", changed=2)
av("add", "model.safetensors")
av("commit", "-m", "after")
av("diff")
artifact = av_json("diff")["artifacts"][0]
print("changed tensors:", [t["name"] for t in artifact["tensors"]["changed"]])
