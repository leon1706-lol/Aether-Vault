# Secrets and personal data

Before anything is committed, AV scans what arrives for keys, tokens, passwords and private keys, in every revision.
**It is a help, not a guarantee: it cannot find everything.**

| `--on-secret` | What happens to a file with a secret |
|---|---|
| (not set) | The migration pauses and lists file, line and kind, never the value |
| `exclude` | The file is left out and the report says so |
| `redact` | The secret is blanked; the report keeps the original hash |
| `import` | The file is imported as it is; the report notes it |

Downloaded copies of files with a secret are deleted at once unless you import them. Values never reach logs, reports
or JSON output. E-mail addresses, phone and bank numbers and telling column names are counted per file as a hint and
stop nothing.

A finished migration keeps its plan, report and manifest; the log and working files are removed after 30 days
(`migrate.retention_days`). For the same scan in an [offline package](offline-package.md), `--encrypt` seals the whole
package.

The working files are the same bytes that go into your repository a moment later, and are not encrypted separately;
they sit in a folder only your user can read.
