#!/usr/bin/env bash
# AV Lite as users install it: its own locked dependencies, no server package, then the Lite tests, then uninstall.
# Run from the checkout with the Python to test on PATH; NAME keeps several runs in one job apart.
set -euo pipefail
work="${RUNNER_TEMP:?}/lite-${1:?usage: ci_lite_install.sh NAME}"
mkdir -p "$work"
python -m pip install --require-hashes -r requirements/ci/build.txt
python -m pip wheel --no-deps --no-build-isolation -w "$work/wheelhouse" . ./packaging/aether-vault-plugin-sdk ./packaging/aether-vault ./packaging/aether-vault-driver

python -m venv "$work/venv"
bin="$work/venv/bin"; [ -d "$bin" ] || bin="$work/venv/Scripts"
PY="$bin/python"
"$PY" -m pip install --require-hashes -r requirements/ci/lite.txt
"$PY" -m pip install --no-deps "$work"/wheelhouse/aether_vault_plugin_sdk-*.whl "$work"/wheelhouse/aether_vault_lite-*.whl
"$PY" -m pip install --require-hashes -r requirements/ci/lite-test.txt

echo "--- no server package came with it"
"$PY" -c "import importlib.util as u, sys; found=[m for m in ('av_main','fastapi','sqlalchemy','uvicorn','redis','alembic','asyncpg','starlette') if u.find_spec(m)]; sys.exit(', '.join(found) or 0)"
"$PY" -c "import sysconfig, pathlib; root = pathlib.Path(sysconfig.get_path('purelib')); print('Install footprint: %.1f MB' % (sum(p.stat().st_size for p in root.rglob('*') if p.is_file()) / 1e6))" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"

echo "--- the Lite tests"
"$PY" -m pytest tests/lite -q -p no:randomly --no-cov

echo "--- uninstalling leaves the repository alone"
mkdir "$work/kept"
(
  cd "$work/kept"
  "$bin/av" init --yes && echo data > a.txt && "$bin/av" add . && "$bin/av" commit -m keep
  find . -type f | sort | xargs cksum > ../before.txt
  "$PY" -m pip uninstall -y aether-vault-lite
  find . -type f | sort | xargs cksum | diff ../before.txt -
)
