# Migration sample: Git LFS + DVC to Aether-Vault

`make_sample.py` builds a small repository shaped like a Git LFS + DVC project; `migrate.py` moves a working tree like
that under Aether-Vault. The step-by-step guide is [docs/guide/migrate-from-git-lfs-dvc.md](../../docs/guide/migrate-from-git-lfs-dvc.md).

```bash
python make_sample.py /tmp/sample            # a tree with real files
python migrate.py /tmp/sample                # init, add, commit
python make_sample.py /tmp/pointer --unfetched
python migrate.py /tmp/pointer               # refuses: model.bin is still an LFS pointer
```
