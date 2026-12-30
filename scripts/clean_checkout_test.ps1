<#
.SYNOPSIS
  Runs the test suite from a clean copy of the working tree: only files git would commit (tracked + untracked, minus ignored),
  in a fresh virtualenv. Catches tests that secretly depend on ignored files (.env, local caches, build output, an old venv).

.PARAMETER Selection
  pytest arguments (default: the whole suite, quietly). Example: -Selection 'tests/test_cli.py -k tag'

.PARAMETER Keep
  Keep the temporary directory afterwards (its path is printed).

.EXAMPLE
  powershell -File scripts/clean_checkout_test.ps1 -Selection "tests/test_formal_inventory.py"
#>
param(
  [string]$Selection = "tests/ -q -p no:randomly",
  [switch]$Keep
)
$ErrorActionPreference = "Stop"
$root = (git rev-parse --show-toplevel).Trim()
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("av-clean-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $work | Out-Null
try {
  Push-Location $root
  $files = git ls-files --cached --others --exclude-standard
  foreach ($f in $files) {
    if (-not (Test-Path -LiteralPath $f -PathType Leaf)) { continue }  # tracked but deleted in the working tree
    $dest = Join-Path $work $f
    New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
    Copy-Item -LiteralPath $f -Destination $dest
  }
  Pop-Location
  Push-Location $work
  python -m venv .cleanvenv
  $py = Join-Path $work ".cleanvenv\Scripts\python.exe"
  if (-not (Test-Path $py)) { $py = Join-Path $work ".cleanvenv/bin/python" }
  & $py -m pip install --quiet -e "packaging/aether-vault-plugin-sdk" -e ".[dev]" -e "packaging/aether-vault[sci]"
  if ($LASTEXITCODE -ne 0) { throw "install failed" }
  & $py -m pytest @($Selection -split ' ')
  $code = $LASTEXITCODE
  Pop-Location
  exit $code
}
finally {
  if ($Keep) { Write-Host "kept: $work" } else { Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue }
}
