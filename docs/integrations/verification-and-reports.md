# Verification and reports

Every item ends in exactly one state: fully preserved, converted, partially preserved, referenced not copied,
unsupported or failed. The report counts separately what was transferred, what was verified and what had its meaning
converted.

| `--verify` | Check |
|---|---|
| `full` (default) | Every file against the source's own hash, or read twice when the source has none; then a second, separate check |
| `sample` | Part of the stored objects are read back |
| `none` | Nothing is compared, and the report says so first |

The second check is done by code that shares nothing with the source readers. For a folder it reads the files from
disk, for Git it asks `git cat-file` and follows Git LFS pointers to the objects on your disk, and for DVC it also reads
DVC's cache through DVC's own hash lists. Where only one way to read a source exists, or an object is not on your disk
(run `git lfs fetch --all` or `dvc fetch --all-commits` first), the certificate says "read again through the same
interface" and counts it as an exception.

The migration's plan, report, source-to-commit table and certificate are kept on the branch `av-imports`, so clones
keep them.

## Health

The report carries a number from 0 to 100, the mean of four parts: completeness, verification, meaning (imported runs
keep their parameters, status, times and each metric's points) and open dependencies (files only referenced). Anything
failed, unchecked, referenced or unanswered keeps it at 89 or below, so 90 and more means nothing is open.

## Questions about one migration

```bash
av migrate report mig_1234abcd --explain data/train.parquet   # why this file was treated this way
av migrate report mig_1234abcd --compare                      # source and result side by side
av migrate plan show mig_1234abcd --tree                      # folders behind each branch and tag
av migrate plan show mig_1234abcd --conflicts                 # names that cannot arrive as they are
av migrate plan show mig_1234abcd --graph                     # the history as a Mermaid graph
av migrate plan show mig_1234abcd --impact                    # files that still name the old tool
```

`--impact` only reads files such as `.dvc/config`, `.gitattributes`, CI files and `requirements.txt`; it changes nothing.

## A stopped run, and a source that moved

`av migrate resume` first lists what it will do: continue, repeat or ask. A killed run is simply resumed and ends with the
same commits.

If the source changed after the plan was made, `--if-source-changed` decides: `pin` (the default) takes only the
revisions the plan saw, `include` takes the newer ones too, `stop` refuses. A source that no longer holds a planned
revision always stops the run.

## After the move

```bash
av migrate verify mig_1234abcd --references   # can the files that were only referenced still be had?
av support-bundle --migration mig_1234abcd    # plan, journal and log for support, names replaced
```

## Personal data and retention

The report counts e-mail addresses, phone and bank numbers and telling column names per file. It is a hint, stops nothing
and cannot find everything. Logs and temporary files of a finished migration are removed after 30 days (set
`migrate.retention_days` in `.av/config`); the plan, report and manifest stay.

