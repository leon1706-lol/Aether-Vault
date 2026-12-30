# What to take

| Option | Takes |
|---|---|
| `--history` (default) | Every revision the source has, with branches, tags, authors and times |
| `--snapshot` | Only the newest revision of every branch and tag |
| `--reference` | Nothing is copied: each file becomes a small `NAME.avref.json` that says where it is |
| `--hybrid` | The newest revision of every branch and tag is copied, older history is referenced |
| `--select PATTERN` | Only names that match (repeatable) |
| `--since TIME` | Only what is newer (ISO 8601) |

Runs of an experiment tracker become one commit per run on a branch `imported-<source>-<experiment>`, with
`runs/<id>/run.json`, every metric point in `metrics.jsonl` and the artifacts. A snapshot keeps all of them.

Some sources only point at a file (a model in another cloud account, for example). Such a file is referenced in every
mode. Referenced files are counted apart and named in the certificate.

```bash
av migrate hydrate            # fetch what was referenced, into the working tree
av migrate hydrate models/    # only below a folder
```

`hydrate` works on the computer that ran the migration, because only its own record says where the source is. If the
source is gone, the file stays a reference and the message names the source.

## Plans

```bash
av migrate plan ./my-project -o plan.json
av migrate plan show plan.json
av migrate plan validate plan.json
av migrate run plan.json --yes
```

The same source and options give the same plan and the same id. A plan that was edited is refused, and so is one whose
source changed after it was made.
