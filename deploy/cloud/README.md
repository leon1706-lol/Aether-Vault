# deploy/cloud

The cloud on one server: Caddy (HTTPS, only ports 80 and 443), the engine, PostgreSQL, Redis and a nightly encrypted
backup. `./deploy.sh` starts it, `./restore-test.sh` proves a backup can be read. The full steps are in
[`docs/operations/cloud-launch.md`](../../docs/operations/cloud-launch.md). Nothing here has run on a real host yet.

`AV_DOMAIN=localhost` gives a self-signed certificate for a trial run.
