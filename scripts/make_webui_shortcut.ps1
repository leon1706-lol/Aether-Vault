<#
.SYNOPSIS
Puts an "Aether Vault" shortcut on the Desktop that opens the web UI like an app (scripts/av_webui_app.ps1).

.DESCRIPTION
The shortcut runs the launcher hidden, so no console window shows. Its icon is the brand icon, copied into
%LOCALAPPDATA%\AetherVault. Run it again to refresh the shortcut after moving the project.

    powershell -File scripts/make_webui_shortcut.ps1
#>
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$launcher = Join-Path $PSScriptRoot "av_webui_app.ps1"
$dataDir = Join-Path $env:LOCALAPPDATA "AetherVault"
New-Item -ItemType Directory -Force $dataDir | Out-Null

# the brand icon (development/brand/logo.svg -> scripts/build_brand.py); a new file name each time sidesteps the Explorer icon cache
$source = Join-Path $root "desktop\src-tauri\icons\icon.ico"
$stamp = (Get-FileHash $source).Hash.Substring(0, 8)
$icon = Join-Path $dataDir "av-$stamp.ico"
Copy-Item $source $icon -Force

$desktop = [Environment]::GetFolderPath("Desktop")
$link = Join-Path $desktop "Aether Vault.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$launcher`""
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = $icon
$shortcut.Description = "Aether Vault web UI"
$shortcut.Save()
Write-Host "shortcut: $link"
