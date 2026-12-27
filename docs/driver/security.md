# Security

- **Verify, then serve.** A layer, chunk or 1 MiB block reaches a program only after its hash matched the mounted commit.
- **Pinned.** A mount shows one commit. A moved branch changes nothing until `av fs refresh`.
- **Local only.** The runtime listens on a user-only Unix socket (Windows: an owner-only named pipe), not on the network.
  Every request and answer also carries a MAC made with a secret only your user can read.
- **Rights end.** A sign-out, an account lock or removal, and a registry that refuses the credential take back the right to read cached registry data.
- **Your folders only.** The Driver folder and its cache are readable by your user alone.
- **Rights.** A cached object is served to a repository or remote only if a commit it resolved with its own credentials holds
  it. A digest alone opens nothing.
- **No policy in the kernel.** The optional kernel modules only hand over finished, verified files.

**Agent rules have a stated limit.** `av driver access` controls mounting, overlays, commits and reads through the Driver. A
program running as your user can still open a mounted folder. For a hard wall between agents, use
[containers](integrations/containers.md).

The general model is in [the security model](../operations/security-model.md) and `development/threat-model.md`.
