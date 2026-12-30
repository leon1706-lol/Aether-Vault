"""A run written by Trackio (read by test_adapter_localtrackers.py). TRACKIO_DIR names the folder."""
import trackio

trackio.init(project="demo", name="first", config={"lr": 0.1, "layers": [1, 2]}, group="g")
for step in range(3):
    trackio.log({"loss": 1.0 / (step + 1), "nan": float("nan"), "note": "hi"}, step=step)
trackio.finish()
