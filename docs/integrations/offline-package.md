# Moving without a connection

A package is one signed file that holds what a source holds: files, history, runs and their links. Make it where the
source is, carry it over, and import it where there is no network.

```bash
av migrate from mlflow ./mlruns --package project.avpkg            # here
av migrate from package project.avpkg --yes                        # there
```

The package is signed with your certificate key; the importer checks the signature and every file's hash and refuses a
changed package. The plan shows the fingerprint of the key that signed it, so compare it with the sender's.

A package travels, so what looks like a password or key is dealt with before it is packed: `av migrate from` asks, and
without a person it writes nothing unless `--on-secret exclude`, `redact` or `import` says what to do.

`--encrypt` seals it with the passphrase in `AV_BACKUP_PASSPHRASE` (never give a passphrase on the command line). On a
FAT32 disk, which cannot hold a file of 4 GiB or more, it is cut into `project.avpkg.001`, `.002` and so on; import the
`.001` file with all parts beside it. A package never overwrites a file, and only reads the source.
