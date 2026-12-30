#!/usr/bin/env bash
# A clean install and uninstall of AV Driver, with AV Lite alone (`lite`) or with AV Main (`main`).
set -euo pipefail
edition="${1:?usage: ci_driver_install.sh lite|main}"
work="${RUNNER_TEMP:?}/driver-$edition"
mkdir -p "$work"
python -m venv "$work/venv"
if [ -d "$work/venv/Scripts" ]; then bin="$work/venv/Scripts"; else bin="$work/venv/bin"; fi
packages=(packaging/aether-vault-plugin-sdk . packaging/aether-vault-driver)
if [ "$edition" = main ]; then packages+=(packaging/aether-vault); fi
for package in "${packages[@]}"; do "$bin/python" -m pip wheel --no-deps -w "$work/dist/" "$package"; done
"$bin/python" -m pip install "$work"/dist/*.whl
cd "$work"
"$bin/av" driver status
"$bin/av" driver doctor || true
"$bin/av" driver enable
"$bin/av" driver disable
"$bin/av" driver uninstall --purge-cache --yes
"$bin/python" -m pip uninstall -y aether-vault-driver
"$bin/av" --version
"$bin/av" driver status
