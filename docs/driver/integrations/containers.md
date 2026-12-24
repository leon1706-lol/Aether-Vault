# Docker and Podman

```bash
av driver enable container
av driver container run --image python:3.12 --repo . --ref v1 --at /data -- python train.py
av driver container cleanup --all
```

The first way that works is used: the host mounts and the container gets the folder read-only (Linux hosts), a helper
container shares its mount, or verified copies in a named volume. Everything made for a job carries its label and is removed
afterwards. Credentials are passed as a file, never as arguments.

On a Linux host, sharing a mount with a container needs the line `user_allow_other` in `/etc/fuse.conf` unless `av` runs as
root: containers usually read as another user.
