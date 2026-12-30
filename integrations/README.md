# integrations

Files that connect Aether-Vault to other tools. Nothing here is part of the Python packages.

| Folder | Holds |
|---|---|
| `grafana/` | A dashboard over `/api/metrics`, with a Migration row; import it and pick the Prometheus data source |
| `prometheus/` | Alert rules: a failed migration, waiting jobs without a worker, a sync conflict |
| `github-action/` | A composite action: install `av`, clone or set up a project, check out a version, commit what the job produced |
| `gitlab/` | The same as a job template for GitLab CI |

`tests/test_monitoring_files.py` keeps every metric they name in step with what the server writes.
`tests/test_ci_integrations.py` runs both scripts, and the Linux plugin job of our own CI uses the action.
