# Export

Take a repository's work out again. The repository is only read, and what has no place in the other tool is named
before anything is written. `--dry-run` says it without contacting the target.

```bash
av migrate to git ../as-git --dry-run
av migrate to git ../as-git
av migrate to dvc ../as-dvc
av migrate to filesystem ../one-version --ref v1
av migrate to s3 s3://team/project
av migrate to huggingface datasets/team/set
av migrate to mlflow http://localhost:5000 --experiment project
av migrate to oci registry.example/team/model:v1 --connection work
```

A destination that already holds something is refused unless you give `--overwrite`.

## To Git

Every branch, tag and commit, with authors, messages and times (in UTC). Annotated tags stay annotated. Files of
50 MiB or more, and files a `.gitattributes` rule of that version names, are stored through Git LFS; a large file
without a rule gets one. The same repository always gives the same Git commits.

Not carried over: metrics, labels on commits, runs, comments, reviews and permissions.

## To DVC

The same Git history, with data in DVC's cache: model and data files (by their ending) and any file of 1 MiB or more
get a `.dvc` pointer and a `.gitignore` line. A file that a `dvc.lock` already tracks keeps only that entry. Run
`dvc checkout` in the new folder to get the files, and `dvc push` once you have added a remote.

Not carried over: metrics, labels on commits, runs, pipeline stages, comments, reviews and permissions.

## To plain files or a bucket

One version, `HEAD` unless `--ref` names another, with `av-export.json` and `SHA256SUMS` beside it. Check it with
`sha256sum -c SHA256SUMS`. `s3`, `azure` and `gcs` sign in with that tool's own settings.

Not carried over: history, other branches and tags, authors and messages, metrics, runs, comments, reviews and
permissions.

## To the Hugging Face Hub

The first-parent history of `--ref`, one Hub commit per commit, with its tags. A new repository is **private**. The
sign-in is that of `huggingface_hub`, or `--connection`.

Not carried over: other branches, both sides of a merge, authors (commits are the signed-in account's; the author is
named in the description), metrics, runs, comments, reviews and permissions.

## To MLflow

One run per commit of the first-parent history, with its metrics, message, author and commit, and the files it
changed as artifacts. The sign-in is MLflow's own (`MLFLOW_TRACKING_USERNAME` and the like).

Not carried over: branches as branches, files that were deleted, runs, comments, reviews and permissions.

## To a container registry

One version as an OCI artifact, one layer per file, named by its path. A tag that exists is only moved with
`--overwrite`. `--allow-private` is needed for a registry on your own computer or network.

Not carried over: history, other branches and tags, authors and messages, metrics, runs, comments, reviews and
permissions.
