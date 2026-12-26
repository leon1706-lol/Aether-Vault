#!/usr/bin/env bash
# The 1.13 -> 1.14 upgrade hazard, reproduced: an in-place upgrade from the single old package lets pip delete the new
# code. This drills the documented procedure and the repair against the newest published 1.12/1.13 release.
#
# Usage: ./scripts/upgrade_drill.sh <wheelhouse with both new wheels>
set -euo pipefail

WHEELS="$(cd "${1:?usage: upgrade_drill.sh <wheelhouse>}" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
PY=python3; command -v python3 >/dev/null 2>&1 || PY=python

venv() {
  "$PY" -m venv "$WORK/$1"
  if [[ -x "$WORK/$1/bin/python" ]]; then echo "$WORK/$1/bin/python"; else echo "$WORK/$1/Scripts/python.exe"; fi
}

check() {  # the new code is there and runs
  "$1" -c "import av_cli, av_main" && "$1" -m av_cli.main --version
}

echo "== documented procedure: uninstall, then install"
A="$(venv a)"
"$A" -m pip install --quiet "aether-vault>=1.12,<1.14"
"$A" -m pip uninstall --quiet -y aether-vault
"$A" -m pip install --quiet --find-links "$WHEELS" "aether-vault"
check "$A"

echo "== repair of an in-place upgrade"
B="$(venv b)"
"$B" -m pip install --quiet "aether-vault>=1.12,<1.14"
"$B" -m pip install --quiet --upgrade --find-links "$WHEELS" "aether-vault"
"$B" -m pip install --quiet --force-reinstall --no-deps --find-links "$WHEELS" "aether-vault-lite"
check "$B"
echo "== 1.14 upgraded in place brings the Driver, installed and inactive"
C="$(venv c)"
"$C" -m pip install --quiet "aether-vault>=1.14,<1.15"
"$C" -m pip install --quiet --upgrade --find-links "$WHEELS" "aether-vault"
check "$C"
"$C" -c "import av_driver"
AV_DRIVER_HOME="$WORK/driver-home" "$C" -m av_cli.main driver status | tee "$WORK/status"
grep -q "installed, inactive" "$WORK/status"

echo "upgrade drill passed"
