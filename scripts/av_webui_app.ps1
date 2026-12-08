<#
.SYNOPSIS
Opens the Aether-Vault web UI like an app: starts Docker Desktop and the compose stack when needed, then opens the UI in its own window.

.DESCRIPTION
The engine container serves the Next.js web UI on http://localhost:3000 (registry API on :8000). The window is a Chromium
"app" window (Edge, else Chrome): no tabs and no address bar. Without either, the default browser opens it. The stack is
left running when the window closes; `-Stop` runs `docker compose stop`.

    powershell -File scripts/av_webui_app.ps1            # start if needed, open the window
    powershell -File scripts/av_webui_app.ps1 -Stop      # stop the stack
    powershell -File scripts/av_webui_app.ps1 -NoWindow  # start the stack only (for checks)
    powershell -File scripts/make_webui_shortcut.ps1     # a Desktop shortcut that runs this
#>
param(
    [int]$Port = 3000,
    [switch]$Stop,
    [switch]$NoWindow
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$url = "http://localhost:$Port/"

function Test-Docker { & docker info *> $null; return ($LASTEXITCODE -eq 0) }
function Test-Ui {
    try { return (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 3).StatusCode -lt 500 } catch { return $false }
}

if ($Stop) {
    if (Test-Docker) { Push-Location $root; & docker compose stop; Pop-Location }
    Write-Host "stack stopped"
    exit 0
}

if (-not (Test-Ui)) {
    if (-not (Test-Docker)) {
        $desktopExe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
        if (-not (Test-Path $desktopExe)) { throw "Docker Desktop is not installed" }
        Start-Process $desktopExe
        for ($i = 0; $i -lt 120 -and -not (Test-Docker); $i++) { Start-Sleep -Seconds 2 }
        if (-not (Test-Docker)) { throw "Docker did not come up within 4 minutes" }
    }
    Push-Location $root
    try {
        & docker compose up -d
        if ($LASTEXITCODE -ne 0) { throw "docker compose up -d failed (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
    for ($i = 0; $i -lt 120 -and -not (Test-Ui); $i++) { Start-Sleep -Seconds 2 }
    if (-not (Test-Ui)) { throw "the web UI did not answer on $url within 4 minutes" }
}

if ($NoWindow) { Write-Host "web UI answering on $url"; exit 0 }

$browsers = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe"
)
$browser = $browsers | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($browser) {
    # its own profile folder keeps the app window apart from the everyday browser
    $profile = Join-Path $env:LOCALAPPDATA "AetherVault\app-profile"
    Start-Process $browser -ArgumentList "--app=$url", "--user-data-dir=`"$profile`"", "--window-size=1500,950"
} else {
    Start-Process $url
}
