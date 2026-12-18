# Owner and admin guide

## The admin key

```bash
av owner init --email you@example.com          # the engine runs in Docker on this computer
av owner init --email you@example.com --direct # the server runs without Docker
av owner login
av owner reset-key
```

`init` writes `Aether-Vault-Admin-Key.txt` to the Desktop and sends only a hash to the server; the key is never printed. Move it
to a password manager and delete the file. On a known device the key is enough; a new one also needs an emailed code (and in the
cloud the two-step code). Five wrong tries lock for 15 minutes. `reset-key --local` works without email on the server itself.

## Admins and developers

```bash
av owner grant person@example.com --role developer
av owner list
av owner revoke person@example.com
```

| Action | Developer | Admin |
|---|---|---|
| Accounts, plans, usage, devices | yes, emails masked | yes |
| Support tickets | yes | yes |
| Prices | view | change |
| Payments and revenue | no | yes |
| Plans, trials, licenses, discounts; suspend; delete | no | yes |
| Roles | no | yes |
| Customer content | no | only with an active support permission, read-only, logged |

The same actions are on the admin dashboard of the desktop and web app.

## Prices

```bash
av owner price list
av owner price set enterprise --base=549 --per-user=32
av owner price adjust --all --by=+10%
av owner price set discount:founding --percent=25 --limit=100
av owner price set service:onboarding --base=249
av owner price history
av owner price undo
```

Every change shows old and new price, who is affected and a warning when a price is below cost, then asks (`--yes` for
scripts, `--dry-run` to look). Before the cloud sells, the command edits `plans.json` in the source checkout and refreshes the
documentation; commit the result. Afterwards it changes the server's price book. A higher price applies to companies after
30 days' notice and to private customers only when they accept it.

## License keys

```bash
av owner license-keygen        # once; back up the private key in ~/.aether-vault/owner/
av owner license issue --help
av owner license list
av owner license revoke ID
```
