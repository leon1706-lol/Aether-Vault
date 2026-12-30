# tests/migration/

The migration engine, its views, governance and proofs of behaviour. `conftest.py` gives every test its own user folder and
never names the developer's registry.

- `golden/` — fixed sample sources with the exact result each must give; `AV_UPDATE_GOLDEN=1` rewrites them after a
  deliberate mapping change.
- `worlds.py` — generated project worlds (a lab, a vision team, a language team, a company) moved end to end.
