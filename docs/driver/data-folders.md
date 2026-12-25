# Data folders

Off until you switch it on:

```bash
av driver enable lake
av fs mount ./d --source s3://bucket/prefix      # also az://, gs://, https://, a folder
av fs adopt ./d --into ./repo -m "import"
```

Data that is not in Aether-Vault, with the same cache. The listing is pinned with each file's version; a changed source file
is an error, never mixed. It has no commit, and status, provenance and receipts say "source data, not versioned". Two writers
of the same file: the second gets a conflict copy. This is weaker than a POSIX cluster file system. S3 is tested against a
compatible stand-in (VersityGW), Azure and Google Cloud against emulators.
