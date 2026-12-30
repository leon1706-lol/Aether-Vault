# Pilot kit

A pilot is two to four weeks with one team that already versions large model or dataset files badly (Git LFS, DVC,
shared drives). The goal is one honest write-up, not a sale.

## Before the first call

- Confirm the team's use is covered: evaluation is free; production use needs a commercial license
  ([licensing boundary](../legal/licensing.md)).
- Pick one repository of theirs and one measurable pain: clone time, storage growth, "which checkpoint produced this?".
- Agree what stays private. Nothing leaves their network; the registry runs on their hardware.

## Week 1: install and mirror

1. `pip install aether-vault`, then `docker compose up -d` for the registry ([15-minute path](../getting-started/15-minute-path.md)).
2. `av migrate .` to bring the project with its history; for loose checkpoints `av init`, add them and commit with `--metric` values
   they already track.
3. Record the baseline: size on disk, time to clone, time to commit a changed checkpoint, today's tooling versus `av`.

## Weeks 2-3: use it for real

- Their training job commits each checkpoint under a run (`av run start`, `AV_RUN_ID` for existing scripts).
- Turn on one policy gate (`av policy set main val_loss "<" --threshold ...`) so a regression cannot be promoted.
- Weekly 20-minute check-in: what broke, what was confusing, which command they wished existed.

## Close

Fill in [the write-up template](pilot-writeup-template.md) together, with their numbers and their words. Ask for
permission to publish it, anonymised if they prefer. Offer the commercial terms only if they ask.

## Support during the pilot

`av support-bundle` gives you a redacted diagnostics file; the [SLA runbook](../operations/sla-runbook.md) is the
procedure. Answer Sev-1 reports the same day.
