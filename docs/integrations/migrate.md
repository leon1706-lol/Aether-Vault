# Your first migration

```bash
pip install aether-vault-lite
av migrate ./my-project --dry-run    # what would happen
av migrate ./my-project              # the same, then asks, then runs
```

`av migrate` recognises a Git repository, the folder of an experiment tracker, a table, a plain folder and more. A web
address or an address such as `hf://org/model` works the same way. Name the source yourself with
`av migrate from NAME SOURCE`.

The result goes into the repository you are in. Outside one, a local folder becomes the repository itself. `--into DIR`
chooses another place. Branches and tags that already exist are kept; the imported ones get `-imported` added.
`--rename heads/main=old-main` gives one another name. At a terminal, `av migrate` asks about each name that cannot
arrive as it is.

## What the plan recommends

Besides what will be copied, the plan says which mode it recommends and why, how sure each conversion is (`exact`:
compared by hash or kept as written; `likely`: a documented mapping; `uncertain`: loses detail), what is not taken
over, and for a source on the network about how many requests and how much traffic it needs. It also lists where the
data travels and says when a step is not encrypted.

## While it runs

```bash
av migrate status
av migrate pause ID          # stops after the revision it is copying
av migrate resume ID         # also after a crash or a lost connection
av migrate cancel ID         # removes what an unfinished run added
av migrate rollback ID       # takes a finished migration back
```

A run that stops keeps what it copied. Files that failed are tried again by `resume`; `--accept-failed PATTERN`
finishes without them and names them in the certificate. An unfinished run ends with exit code 30.

## Look before anything moves

With AV Driver and its filesystem module (`av driver enable fs`), `--preview FOLDER` copies and checks as usual, then
stops before a branch or tag is moved and mounts the result read-only:

```bash
av migrate ./my-project --preview ./look
av fs unmount ./look
av migrate resume ID           # finishes; `av migrate cancel ID` drops it instead
```

Large files whose source states a SHA-256 are fetched by the Driver's download engine while its transfer module is on. With the
cache module on as well, such a file is kept in the Driver's cache and a later import from the same source does not
download it again.

## Passwords and keys

When a file holds what looks like a password, token or private key, nothing is moved until you choose:

| `--on-secret` | Effect |
|---|---|
| `exclude` | The file is left out |
| `redact` | The secret is blanked; the report notes it and the original hash |
| `import` | The file is taken as it is |

The check covers the history, not only the newest version. It recognises known shapes and cannot find everything.

## Afterwards

```bash
av migrate report ID                    # or --format html
av migrate verify ID --against-source   # compare again
av migrate certificate show ID
```

Nothing is pushed on its own. Add `--push`, or run `av push` later.

## From Python

```python
from av_sdk import Migration

migration = Migration.from_path("./my-project")
print(migration.plan().summary())
print(migration.run().report()["counts"])
```
