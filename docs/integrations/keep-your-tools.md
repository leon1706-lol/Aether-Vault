# Keep your commands

Git LFS, DVC and MLflow can store their files in Aether-Vault while you go on working as before. Each uses the tool's
own extension point and changes only the project's local settings, after showing them. Success is reported to the tool
only once the commit is on disk. Files are committed to a branch `bridge-<tool>`.

```bash
av bridge setup git-lfs      # or dvc, mlflow
av bridge status
av bridge remove git-lfs     # the stored files stay in AV
```

| Tool | How it works |
|---|---|
| Git LFS | AV is set as the project's transfer agent; `git lfs push` and `pull` go to AV |
| DVC | A server on `127.0.0.1` with a random token; start it with `av bridge serve`, then use `dvc push` and `pull` |
| MLflow | Artifacts of `avmlflow` locations are stored in AV; runs stay in MLflow |

`--repo DIRECTORY` keeps the files in another AV repository than this project.
