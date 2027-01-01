# Security invariants

Each invariant names the code that enforces it and the checks that would fail if it broke. Mutation runs (`python scripts/mutation_check.py`) cover the pure-logic modules marked below.

| Invariant | Enforced in | Checked by |
|---|---|---|
| A tree path from a remote or a commit never leaves the repository: no `..`, absolute, drive, device-name or link-parent path is written, removed or stored. | `av_core/relpath.py`, `av_engine/pathsafe.py`, `materialize._materialize_tree`, server `tree_problem` | `tests/test_audit_paths.py`, fuzz target `rel_path`, mutation (`relpath`, `pathsafe`) |
| A CAS object id is the sha256 of the exact stored bytes; a read returns nothing unless the bytes match. | `av_engine/casobj.py` | `tests/test_audit_cas.py`, formal `CasObject` spec, mutation (`casobj`) |
| A restored file is verified piece by piece and as a whole, and replaces the destination only when everything matched. | `objects.materialize_file` | `tests/test_audit_restore.py` |
| The registry stores only commits whose hash it recomputed, within bounded size, depth and piece counts. | `server.push_commit`, `_expected_commit_hash`, `tree_problem` | `tests/test_audit_commit_integrity.py` |
| A sandbox job id never becomes a path or a name unchecked. | `av_areas/sandbox/service/ids.py` and each driver | `tests/test_audit_sandbox.py`, mutation (`ids`) |
| A fetched action log runs only when signed by a trusted key, as structured argv, on a non-local driver, after confirmation. | `av_areas/sandbox/service/replay_policy.py`, `av_areas/sandbox/service/replay.py` | `tests/test_audit_sandbox.py`, mutation (`replay_policy`) |
| Tenancy enforcement never starts on shared storage without an explicit acknowledgement, or with a superuser database role. | `av_server/edition.tenancy_problems`, `database.app_role_problem` | `tests/test_audit_deploy.py` (including a real Postgres role) |
| The Helm chart refuses anonymous access and memory-backed limits across several replicas. | `deploy/helm/aether-vault/templates/_helpers.tpl` | `tests/test_helm_chart.py` (renders with helm) |
| The registry token never appears in a URL sent to a server or in browser storage. | `av_cli/docker_runtime._open_browser`, `av_server/handoff.py`, `webui/src/lib/session.ts` | `tests/test_audit_deploy.py`, vitest `TokenGate`, `security-headers` |
| A migration never runs or unpickles anything from a source, and never writes to it. | `av_integrations/adapters/`, `migration/engine.py` | `tests/migration/`, `tests/integrations/` |
| A plugin installs only with a valid, newer store index entry and matching file hashes, or with `--allow-unlisted`; a blocked one never. | `av_integrations/plugins/` | `tests/integrations/test_store_scripts.py`, formal `PluginTrust`, `StoreIndex` |
| A held project's data is not removed by any delete path of the registry. | `av_server/holds.py` | `tests/test_legal_hold.py`, formal `LegalHold` |
| A failed identity provider refuses the login instead of crashing. | `av_server/sso_oidc.py`, `sso_saml.py` | `tests/live_idp/` (Keycloak live; Okta and Entra when their secrets exist) |
