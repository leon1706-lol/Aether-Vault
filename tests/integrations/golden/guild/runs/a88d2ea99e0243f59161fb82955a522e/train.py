"""The script Guild AI runs to make a run (read by test_adapter_localtrackers.py)."""
lr = 0.1
for step in range(3):
    print("step: %d" % step)
    print("loss: %f" % (1.0 / (step + 1)))
with open("model.bin", "w") as out:
    out.write("w")
