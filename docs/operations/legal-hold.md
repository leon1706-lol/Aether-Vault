# Legal hold

A legal hold stops anything on the registry from deleting a project's data until somebody releases the hold. It is
part of AV Main.

```bash
av hold set my-project --reason "Case 2026-117"
av hold list
av hold show my-project
av hold release my-project --reason "Case closed"
```

Setting and releasing need the scope `hold:manage`. Both take a reason, and both are written to the audit log. The
[evidence file](../guide/teamwork.md) lists every hold.

## What a hold stops

| Action | While the project is held |
|---|---|
| Deleting the project or one of its branches, emptying the trash | Refused |
| The daily purge of the trash | Skips the project |
| Deleting or force-moving a tag | Refused |
| Pruning events, by hand or during garbage collection | Keeps the project's events |
| Pruning audit records | Keeps all records of the workspace, because a record does not always name a project |
| Deleting a lapsed cloud workspace's data | Skips the workspace |
| Deleting an account that belongs to the workspace | The account is switched off; its data stays until the hold ends |
| Moving files to another storage place | The old copies are kept |

A refused request gets `policy_denied` (exit code 16) with the reason `legal hold`, and the refusal is recorded.
Garbage collection needs no special case: it only removes files that no commit and no record refers to, and a held project keeps
all its commits. New commits can still be pushed.

With `AV_MIGRATION_FOUR_EYES=1` the person who set a hold cannot release it; a second person has to.

## What a hold cannot do

It works on the registry. Clones on people's own computers, exports and backups are outside its reach. Whoever can
change the database directly can also get around it.
