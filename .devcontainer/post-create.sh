#!/usr/bin/env bash
# Dev container setup: editable install with dev+sci extras, docs requirements, Lean via elan (isolated under $HOME), git hooks.
set -euo pipefail
pip install -e ".[dev,sci]" -r requirements/docs.txt
curl -sSfL https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh -s -- -y --default-toolchain none
git config core.hooksPath .githooks
echo "Ready. Try: av test --meta   |   av prove (first build downloads Mathlib's cache)"
