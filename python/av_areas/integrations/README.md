# `integrations`

Bringing projects in from other tools, keeping those tools working, plugins and webhooks. `av import-*` takes in one
checkpoint or MLflow run made before av watched it (`service/backfill.py`, which the framework plugins use too). AV Lite; `av webhooks` and the
organisation, transfer and worker parts of `av migrate` need AV Main.

```
av migrate ./old-project          # plan, show, ask, import
av connection add hub --kind huggingface
av bridge setup dvc
av plugin search mlflow
av webhooks add https://example.org/hook --secret S
```

- `area.py` declares every operation; `contracts.py` the requests.
- `command/` asks and shows; `service/` does the work and calls the engine in `python/av_integrations/`
  (migration, adapters, bridges, plugins and the organisation rules). This area is the only one that may import it.
- `server/` holds the migration and webhook routes and their tables.
- Needs: Git for Git sources; the extra of a source or bridge for its tool; AV Driver for `--preview`.
