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

## Another tool's data

```bash
av fs mount ./m --source hf://org/model@main             # hf://datasets/org/name for a dataset
av fs mount ./m --source lakefs://repository/branch/prefix
av fs mount ./m --source oci://host/name:tag
av fs mount ./m --source ollama://llama3:latest          # from this computer's Ollama folder
```

These are read-only. The revision is resolved once, when the folder is opened, and a downloaded file that does not match the
hash the source gives is refused. `av fs adopt` brings the data into a repository.

| Source | Sign-in and address |
|---|---|
| Hugging Face | `HF_TOKEN`, `HF_ENDPOINT` |
| lakeFS | `LAKECTL_SERVER_ENDPOINT_URL`, `LAKECTL_CREDENTIALS_ACCESS_KEY_ID`, `LAKECTL_CREDENTIALS_SECRET_ACCESS_KEY` |
| OCI registry | `AV_OCI_USER`, `AV_OCI_PASSWORD`; `AV_OCI_PLAIN_HTTP=1` for a registry without TLS |
| Ollama | `OLLAMA_MODELS` |

An internal address also needs `--allow-private`.
