"""A repository written by the real `aim` package (read by test_adapter_aim.py)."""
import sys

import aim

root = sys.argv[1]
run = aim.Run(repo=root, experiment="vision", system_tracking_interval=None, capture_terminal_logs=False)
run.name = "first"
run["hparams"] = {"lr": 0.001, "layers": [1, 2]}
run.add_tag("baseline")
for i in range(5):
    run.track(1.0 / (i + 1), name="loss", step=i, epoch=0, context={"subset": "train"})
    run.track(2.0 / (i + 1), name="loss", step=i, context={"subset": "val"})
run.track(aim.Text("hello"), name="note", step=0)
try:
    import numpy as np
    from PIL import Image
    run.track(aim.Image(Image.fromarray(np.zeros((4, 4, 3), dtype="uint8"))), name="pic", step=0)
except ImportError as e:
    print("img", e)
run.log_info("done")
run.close()
r2 = aim.Run(repo=root, system_tracking_interval=None, capture_terminal_logs=False)
r2.track(float("nan"), name="bad", step=0)
r2.close()
