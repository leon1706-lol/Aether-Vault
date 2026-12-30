# Migration compliance

!!! warning "Draft, waiting for legal review. Not legal advice."

    This page says which functions of AV Main are commonly used for retention and data-protection duties. Whether
    they meet yours is a question for your own lawyer or data-protection officer.

## Company rules for migrations

`av policy company set --migration rules.json` stores rules that every organisation migration must pass. They are
checked when a job is approved and again when a worker takes it, so a rule changed after the approval sends the job
back for a new one. `av policy company test rules.json --plan plan.json` shows what rules would say without saving
anything.

| Key | Meaning |
|---|---|
| `sources`, `targets` | Allowed source addresses and target projects; `*` matches any text |
| `regions` | Allowed regions of source and target. An unknown region is refused |
| `conversions`, `data_classes` | What a plan may convert or hold. A plan that does not list them is refused |
| `secrets` | Allowed actions for found secrets: `exclude`, `redact`, `import` |
| `unencrypted_paths` | `false` refuses a plan with a data path that is not encrypted |
| `retention_days` | Longest time a plan may keep temporary data |
| `max_bytes` | Largest job; the size must be known |
| `require_approval` | The person who asks for a job cannot approve it |
| `verify` | Lowest verification: `sample` or `full` |

Region rules rest on what the storage provider reports or what an admin entered.

## Which function helps with what

| Typical duty | Function | Limit |
|---|---|---|
| Record who moved which data, and when | Audit log, job events, `av compliance export` | The export covers this registry only |
| Approval by a second person | `require_approval`, `AV_MIGRATION_FOUR_EYES=1` | Whoever can change the database can get around it |
| Keep data while a matter is open | [Legal hold](legal-hold.md) | Clones, exports and backups are outside its reach |
| Keep data only as long as needed | Project deletion and the trash, event and audit pruning, `retention_days` | Deleting removes files from the registry; it does not wipe a disk |
| Keep data in a region | `regions` | Rests on the provider's statement |
| Give no more access than before | `av migrate org permissions show`, then `apply` | An unclear old right becomes read |
| Restore after loss | `av admin backup`, [Disaster recovery](dr.md) | A backup is as old as its last run |

## The evidence file

`av compliance export` writes one signed ZIP with the audit trail, lineage, approvals, access list, legal holds and
migration jobs with their reports.
