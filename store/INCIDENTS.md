# When something is wrong with a plugin

1. **Report:** privately, as `SECURITY.md` describes: plugin id, version, what it did.
2. **First answer:** within three working days.
3. **Check:** the listed files are downloaded and compared with the report.
4. **Block:** the entry gets `"status": "blocked"` and a `reason`, and the index is rebuilt. Clients take it at their next
   index check (at the latest after 24 hours online) and before every plugin start while online.
5. **Notice:** the reason is shown by `av plugin` and on the plugin's page, and the publisher is told.
6. **Users:** run `av plugin doctor`, remove the plugin, and change any password or key it could reach.
