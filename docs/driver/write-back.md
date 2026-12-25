# Write-back

Off until you switch it on:

```bash
av driver enable writeback
av fs mount ./w --repo . --ref work --mode writeback
av fs sync ./w --wait
```

Files are safe in the overlay first, then committed in groups and pushed. The branch only moves forward: changes by others to
other files are kept, and a change to the same file sends yours to a branch of its own with a message. The checked-out branch
is refused; protected branches need `--allow-protected` and company permission. Unsent data is limited (10 GB by default);
writes wait rather than get lost. With `--sync`, `fsync` returns when the registry has the data.
