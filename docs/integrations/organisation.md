# Organisation migration (AV Main)

## What is there

```bash
av migrate org discover github:your-org --connection github
av migrate org discover s3://your-bucket/
```

`discover` takes `github:ORG`, `gitlab:GROUP` (subgroups too), `huggingface:AUTHOR`, `wandb:ENTITY`, `clearml:`,
`mlflow+https://SERVER`, `sagemaker://REGION`, `vertex://PROJECT/LOCATION`, `databricks+https://HOST`,
an `azureml://` workspace address and a bucket or container address. It lists one row per thing that can be moved, with its size
where the service gives one, and changes nothing. ClearML needs a connection with the server's address; W&B needs the
`wandb` package.

## Batches, jobs and approval

```bash
av migrate org connection share github
av migrate org batch create week-1 --window 22:00-06:00
av migrate org job add --batch BATCH --source ADDRESS --target PROJECT --connection github
av migrate org dry-run    # order, size, time, users, region, secrets, what stays behind, rules
av migrate org approve JOB
```

A connection can carry limits, which every worker keeps: `av migrate org connection share github --parallel 2
--workers 4 --limit-rate 20000000 --requests-per-second 10` means two jobs at once through it, four files at once per
job, 20 MB and ten requests a second per job. The company rule `"max_jobs": 5` caps the jobs running at once, whatever
their connection. On Linux and macOS a worker also copies fewer files at once while the processor is busy, and every
run pauses when a disk fills up or the source says to wait. Memory and processor caps for the worker itself are set on
its container. Request limits do not reach sources that use the other tool's own package (W&B, Comet).

A shared connection's secret is given only to a worker that holds a job. Rights of the old system are turned into
suggested roles with `av migrate org permissions`; nothing is granted without a confirmation.

## Certificates

A worker sends the [certificate](certificate.md) of each finished move with its report. The registry checks the
signature, keeps the certificate, writes its hash into the audit chain and, where an audit signing key is set, signs
that hash with the organisation's key. `av migrate org certificates` lists them, `av migrate org certificates ID -o
FILE` writes one out for checking, and the evidence file contains them all.

## The worker

Approved jobs are carried out by a worker: `av migrate worker --server URL` on any computer that reaches the source,
with a token that has `migration:write` in `$AV_API_TOKEN`. The registry's container can be one too
(`AV_MIGRATION_WORKER=1`). Several may run; each job is held by one at a time, and a job whose worker disappears is
taken over after its lease runs out, without committing anything twice. A repeating job syncs the project it moved
before. The connection's secret is handed only to the worker holding the job and is kept in memory.

Each job runs in a process of its own, so a job that crashes or runs out of memory is reported and the worker goes on.

A job may name a folder of the worker's computer only below the folders in `AV_MIGRATION_LOCAL_ROOTS` (empty by
default). Before it moves anything, the worker checks the company rules again against what the source really holds:
size, verification, encryption and region.

