# Monitoring

A registry answers `GET /api/metrics` in the Prometheus text format to a token with the `admin` scope. Scrape it,
then load the two files from the `integrations/` folder of the source repository:

| File | What it gives |
|---|---|
| `integrations/grafana/aether-vault.json` | A Grafana dashboard: requests, request time, memory, webhook queue, and a Migration row |
| `integrations/prometheus/alerts.yml` | Alerts for a failed migration, approved jobs waiting without a worker, and a sync conflict |

## Migration numbers

| Metric | Meaning |
|---|---|
| `av_migration_jobs{state}` | Organisation migration jobs in each state |
| `av_migration_workers` | Workers holding a job now |
| `av_migration_waiting_seconds` | Age of the oldest approved job that no worker has taken |
| `av_migration_sync_conflicts` | Sync conflicts reported so far |

## Messages and webhooks

`av alerts add` sends a message by email, Slack or Teams for `migration_approval`, `migration_finished`,
`migration_failed` and `sync_conflict`. Webhooks receive the events `migration.finished`, `migration.failed` and
`sync.conflict`.
