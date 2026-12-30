# Governance (AV Main)

## Rules

Company rules can limit what may be migrated. See what new rules would say to a plan before saving them:

With `"unencrypted_paths": false`, a plan whose source or sign-in address is plain `http://` or `git://` is refused.
This is about the way over the network; whether the disks are encrypted is not something AV can see.

```bash
av policy company show
av policy company test rules.json --plan plan.json
```

A region rule covers every place the data is: the source (read from an S3 or Google bucket where possible, else the
connection's `--option region=...`), the registry (`AV_REGION` on the server) and the worker that holds temporary data
and Driver cache (`av migrate worker --region`, or `AV_WORKER_REGION`). An unknown one is refused. This rests on what
the provider and you state.

## Users and rights

A hosting service lists everyone who has access through a team or group as a member with a level, and AV maps those
people one by one; AV itself has roles, not groups. Old users and groups are matched to AV users and turned into **suggested** roles. Nothing is applied until an
administrator confirms, and never more than the person had before or the administrator holds.

```bash
av migrate org users map SOURCE NAME USERNAME
av migrate org permissions show JOB
av migrate org permissions apply JOB
```

The worker asks GitHub, GitLab and Hugging Face who had access, with the job's connection; the names are matched to AV
users per platform (`github`, `gitlab`, `huggingface`). Hugging Face states no role in its member list, so those are
marked unclear and get the smallest right. For any other system, give the list in the job's plan:
`"permissions": [{"user": "ada", "level": "write"}]`.

## Two people

With `AV_MIGRATION_FOUR_EYES=1` nobody approves a job they requested or whose plan they replaced, and a changed plan loses its
approval. The company rule `"require_approval": true` does the same, and then the user who approved a job may not be
the one whose token runs it. Projects matching `"sensitive": ["secret-*"]` also need one of the users named in
`"approvers": ["ann"]`.

## Legal hold

A held project's data cannot be deleted: [legal hold](../operations/legal-hold.md).
