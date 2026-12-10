# .githooks

`pre-commit` runs the fast guards: `ruff check`, `av prove --check-sorry`, the docs facts and generated-reference freshness checks, and the
docs-link and formal-inventory tests. Enable it once per clone: `git config core.hooksPath .githooks`. It needs only Python and the dev
install, not Lean. Set `PYTHON=` to pick an interpreter.
