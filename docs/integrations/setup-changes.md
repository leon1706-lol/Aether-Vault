# Changes to your setup

After a migration AV can propose what your scripts, CI files and workflow files need.

```bash
av migrate suggest ID             # writes av-setup.patch and prints it
av migrate suggest ID --apply     # shows it again, asks, makes one commit
```

`--apply` needs a clean working tree, and `av revert` undoes the commit. AV only touches patterns it knows and lists
what it saw and left alone: tracker calls get a `link_run()`, `git lfs pull` and `dvc pull` get the matching `av` step,
`.gitattributes` becomes `.avattributes`. Training plugins and `link_run()` need AV Main; AV Lite leaves them out and
names them once. From `dvc.yaml`, `MLproject` and W&B sweep files it writes a proposal for `av repro` or `av sweep`
where every step can be expressed. The original files always stay.
