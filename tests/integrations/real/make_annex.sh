#!/usr/bin/env bash
# A repository made by `git annex` (read by test_adapter_gitannex.py).
set -euo pipefail
mkdir -p "$1"
cd "$1"
git init -q -b main
git config user.name "av test"
git config user.email av@example.com
git annex init -q demo >/dev/null
printf one > a.bin
printf "two two" > b.bin
git annex add -q a.bin b.bin
git commit -qm annexed
git annex unlock -q b.bin
git commit -qm unlocked
git annex addurl -q --relaxed --file=web.bin https://example.org/web.bin
git commit -qm web
