# Plugin Store

The store lists migration sources, export destinations and training plugins. The same list is on the
[website](https://leon1706-lol.github.io/Aether-Vault/store.html), in the desktop app and behind `av plugin`.

| Label | Meaning |
|---|---|
| **Admin · Verified** | Made and maintained by Aether-Vault |
| **Public** | Written by others. We check their package automatically; we do not review or guarantee them |

```bash
av plugin search mlflow
av plugin info ID            # publisher, licence, permissions, versions, how it was tested
av plugin install ID         # asks first
av plugin update
av plugin rollback ID
av plugin remove ID
```

Included sources need no installation. In AV Lite, `framework` and `workflow` plugins need AV Main.

## The same plugins elsewhere

```bash
av plugin list --lock plugins.lock
av plugin install --lock plugins.lock
```

## Submitting a plugin

Fill in the "Plugin submission" form on GitHub. Automatic checks read the package, its manifest, licence and known
vulnerabilities and run its tests without any permission or secret; a plugin is listed once the owner merges it.
While the tests run, without a network, AV watches what the plugin itself does: an address, a file or a program that
its manifest does not declare fails the check. It sees what goes through Python, so it is a help, not a sandbox.

Each listed version also shows two facts, so you can judge a Public plugin:

- **Attested by its repository**: PyPI holds an attestation that a Trusted Publisher of the named GitHub or GitLab
  repository uploaded the file.
- **Rebuilt from source**: building the tagged source again gave the same files as the package on PyPI.

"No" does not block a listing; it means that link from the package back to the source is not shown. The packages of
listed plugins are checked for known vulnerabilities again every week.
The rules are in [`store/POLICY.md`](https://github.com/leon1706-lol/Aether-Vault/blob/master/store/POLICY.md).

## Reporting a plugin

See `SECURITY.md`. A blocked plugin is never installed, and an installed one is switched off at the next check, with
the reason shown.
