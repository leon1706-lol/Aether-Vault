# Cache settings

Size comes from the [profile](../configuration.md). `av driver cache pin NAME DIGEST...` keeps objects,
`cache priority N DIGEST...` or `cache priority N --repo . --path models/` changes what goes first, `cache quota SCOPE SIZE` limits one user or workload, and
`av driver cache warm --repo . --ref main --path models/` downloads ahead of time.
