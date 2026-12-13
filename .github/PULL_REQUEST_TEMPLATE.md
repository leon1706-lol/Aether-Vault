# Pull Request

## What does this change?

<!-- One or two sentences: the problem/feature and the approach. Reference issues with #NN. -->

## Related phase / issue

- Issue: #
- CHANGELOG Phase entry: `development/CHANGELOG.md` → `## Phase N — <title>` appended?

## Checklist (see CONTRIBUTING.md & Essential-Tasks.md)

- [ ] Tests added/extended for every touched surface (CLI / core / server / plugins)
- [ ] Full suite green: `pytest tests/ -q` (Docker-dependent tests may skip locally)
- [ ] webui suite green if `webui/` touched: `cd webui && npm test`
- [ ] **Manual debugging session** done in a scratch repo with the real `av` binary
      (what did it catch? note it below — this step has caught real bugs unit tests missed)
- [ ] README/docs updated: README area table, generated reference (`python scripts/build_docs.py`), roadmap flips, diagram edges
- [ ] `development/CHANGELOG.md` phase entry appended; `Probleme.md` only if a real bug surfaced
- [ ] No new top-level imports that slow cold-start (`client`/`aether_core`/`ui` stay lazy)
- [ ] Backwards compatibility considered per VERSIONING.md (additive > breaking)
- [ ] Guards green: `av test --meta` (docs links/facts, module-has-test, verification matrix, CI map) and `av test --formal`
- [ ] Modeled logic changed? Spec updated, `av prove --regen-cases` run, `formal/inventory.json` still classifies every function
- [ ] Generated docs fresh: `python scripts/build_docs.py --check` and `python scripts/docs_facts.py`
- [ ] Safety-critical module touched? `python scripts/mutation_check.py` shows no new survivors
- [ ] Obsidian vault regenerated (`Aether-vault-Obsidian-Vault/Essential-Tasks.md`)

## Manual verification notes

<!-- Commands you ran against a live repo and what they printed. -->
