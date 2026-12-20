# Remotes in AV Lite

A repository needs no remote. Add one when you want a copy somewhere else, or want to share work.

## Manage remotes

```bash
av remote add origin https://registry.example.com
av remote list
av remote set-url origin https://new.example.com
av remote remove backup
```

## Send and receive

```bash
av push
av pull
av fetch model.bin
av clone PROJECT_ID my-copy --remote-url https://registry.example.com
```

A push sends only what the remote lacks. An interrupted push or download continues where it stopped. Everything you
receive is checked against its hash before it is stored.

## Sign in

Use the one that matches your registry:

```bash
av auth set-token
av account add work --url https://registry.example.com
av login
```

AV Lite never sends a token over plain `http` to another computer. Use `https`. On a network you trust, you can
allow it for one remote with `av remote set-url origin URL --allow-insecure-auth`.

## When the remote is down

A commit is saved on your computer first. If the upload fails, it waits in a queue. Run `av push` later. Nothing is
lost.

## When both sides changed

`av push` says which branch moved. Run `av pull`, then push again. If both changed the same file, `av merge` asks you
to pick a side with `av merge --resolve PATH --ours` or `--theirs`. You can also edit the file and `av add` it. Both
versions stay in the history.

## Cloud sync

```bash
av cloud on
av cloud status
```

Cloud sync is optional and needs a hosted plan. Your local repository works the same without it.

## Hosting a registry

Running your own registry needs AV Main. See [upgrade to AV Main](upgrade-to-main.md).
