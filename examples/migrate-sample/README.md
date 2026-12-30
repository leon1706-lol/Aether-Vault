# Migration sample: Git LFS + DVC to Aether-Vault

`make_sample.py` builds a small Git project with a Git LFS weights file and a DVC-tracked table. `av migrate` brings it over
with its history; the step-by-step guide is [docs/guide/migrate-from-git-lfs-dvc.md](../../docs/guide/migrate-from-git-lfs-dvc.md).

```bash
python make_sample.py /tmp/sample
av migrate /tmp/sample --into /tmp/moved     # shows the plan, then asks
python make_sample.py /tmp/pointer --unfetched
av migrate /tmp/pointer --into /tmp/moved2   # not finished: the LFS content of model.bin is not there
```
