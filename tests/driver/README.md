# tests/driver

Tests of AV Driver and of the contract it reads through. One folder per area: `core` (storage contract, lifecycle, IPC),
and later `filesystem`, `io`, `cache`, `security`, `compatibility`, `platforms`, `performance`, `overlay`, `accel`,
`container` and `formal`.

`stubregistry.py` is a small in-process registry that serves a local repository (health, projects, refs, commits, objects
with ranges) and can misbehave on request: it ignores ranges, answers a wrong `Content-Range`, drops commit payloads,
forces a status or flips a byte. The I/O fault server builds on it.

Tests import `av_sdk` and `av_cli` (not `python.av_cli`) wherever they compare exception classes, because the two names are
two different module objects.
