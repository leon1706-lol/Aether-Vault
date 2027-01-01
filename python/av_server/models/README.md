# models

The registry's tables, one file per topic, on the one `Base` in `base.py`. Import from `av_server.models`: it
re-exports every table. A new table needs a migration (`../migrations/versions/`) and, in `__init__.py`, its place in
`PLATFORM_TABLES` or `WORKSPACE_TABLES` if it is one of those.
