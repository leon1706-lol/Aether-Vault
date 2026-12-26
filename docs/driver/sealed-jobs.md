# Sealed jobs

```bash
av driver job seal --repo . --ref v1 -o job.json
av driver job run job.json -- python train.py
av driver job verify job.json
av driver job release job.json
```

`seal` pins, downloads, verifies and protects the files and writes a signed list of their hashes. `run` mounts exactly that,
passes on the command's exit code and writes a receipt. It controls the mount, not other files on the computer. Unreleased
jobs expire after 30 days. A CI example is in `examples/driver/ci/`.
