# From an empty server to the first sale

Nothing here has been run against a real host, domain or payment provider yet.

## Before you start

- A business registration, imprint, and terms, privacy, licence texts and VAT checked by someone qualified.
- A server (4 GB RAM or more) with Docker, and a domain whose DNS points to it.
- A mail account that can send through SMTP.
- Accounts at Stripe and/or Paddle.

## Install

```bash
git clone https://github.com/leon1706-lol/Aether-Vault.git && cd Aether-Vault/deploy/cloud
cp .env.example .env          # set the domain and mail settings
./deploy.sh                   # creates random passwords, starts the stack
pip install aether-vault
av owner init --email you@example.com --container aether-cloud-engine --key-file ./admin-key.txt
```

Move `admin-key.txt` into a password manager and delete it. Sign in with `av owner login --url https://your.domain` and turn
on two-step codes on the Account page.

Only ports 80 and 443 are open. Caddy gets the certificate, serves the web UI and passes `/api` to the registry.

## Before selling

1. `av owner license-keygen`, and back the key up.
2. Run the restore test: `./restore-test.sh`.
3. `av owner launch-check` until it is green.
4. Add live keys and webhooks, then set `AV_BILLING_MODE=live` and restart.
5. Make one real purchase and one refund yourself.
6. Set `cloud_live` to `true` in `website/site.config.json` and publish the site; write to the waitlist.

With Stripe you calculate and report VAT yourself. Paddle sells in its own name and handles it.

## Backups

The `backup` service writes an encrypted dump and object archive every night to `./backups`; copy them off the server.
