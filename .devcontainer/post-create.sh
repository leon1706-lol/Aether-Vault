#!/usr/bin/env bash
# Dev container setup: hash-locked editable install with dev+sci extras, docs requirements, Lean via elan (isolated under $HOME), git hooks.
set -euo pipefail
pip install --require-hashes -r requirements/ci/build.txt -r requirements/ci/dev-sci.txt
pip install --no-deps --no-build-isolation -e .
pip install --require-hashes -r requirements/ci/docs.txt
ELAN_VERSION=v4.5.0
ELAN_SHA256=797beeb1244d07a6887942f85b32b5c03339c5a69adbb24ffa6ca747eb6bd5e4
curl -sSfL "https://github.com/leanprover/elan/releases/download/${ELAN_VERSION}/elan-x86_64-unknown-linux-gnu.tar.gz" -o /tmp/elan.tar.gz
echo "${ELAN_SHA256}  /tmp/elan.tar.gz" | sha256sum -c -
tar -xzf /tmp/elan.tar.gz -C /tmp && /tmp/elan-init -y --default-toolchain none && rm -f /tmp/elan.tar.gz /tmp/elan-init
git config core.hooksPath .githooks
echo "Ready. Try: av test --meta   |   av prove (first build downloads Mathlib's cache)"
