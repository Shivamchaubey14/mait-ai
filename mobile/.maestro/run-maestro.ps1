# =======================================================================================
#  UI inspection with Maestro (this development PC) — walks the app on a USB-connected
#  Android phone inside Expo Go and saves a screenshot of every screen.
#
#  Before running:
#    1. dev_start_all.ps1 is running (backend + Expo).
#    2. The phone is plugged in with USB debugging on, and Expo Go is installed.
#  Usage (from D:\mait-ai\mobile):  powershell -ExecutionPolicy Bypass -File .\.maestro\run-maestro.ps1
#  Admin sections:                  ... -File .\.maestro\run-maestro.ps1 -AdminPassword '<password>'
#  One flow only:                    ... -File .\.maestro\run-maestro.ps1 -Flow 03-ai-flow-sexed
#  Screenshots land in             D:\mait-ai\mobile\.maestro\out\<timestamp>\
# =======================================================================================
param(
    [string]$Flow = '',
    [string]$AdminUser = 'admin',
    # Not stored in this file (the folder is copied to the server). Pass -AdminPassword, or set
    # $env:MAIT_ADMIN_PASSWORD before running. Only the admin-sections flow needs it.
    [string]$AdminPassword = $env:MAIT_ADMIN_PASSWORD
)

$ErrorActionPreference = 'Stop'
$here    = $PSScriptRoot
$maestro = 'D:\Dev\maestro\bin\maestro.bat'
if (-not (Test-Path $maestro)) { Write-Error "Maestro not found at $maestro"; exit 1 }

# No analytics leave this PC.
$env:MAESTRO_CLI_NO_ANALYTICS = '1'
$env:MAESTRO_CLI_ANALYSIS_NOTIFICATION_DISABLED = 'true'
# Maestro talks to the phone through adb (shipped with scrcpy on this PC).
$adbDir = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter adb.exe -ErrorAction SilentlyContinue |
          Select-Object -First 1 -ExpandProperty DirectoryName
if ($adbDir) { $env:PATH = "$adbDir;$env:PATH" }

$ip = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like '192.168.*' } |
      Select-Object -First 1 -ExpandProperty IPAddress
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$out   = Join-Path $here "out\$stamp"
New-Item -ItemType Directory -Force $out | Out-Null

$target = if ($Flow) { Join-Path $here "flows\$Flow.yaml" } else { $here }
& $maestro test $target `
    --test-output-dir $out `
    -e EXPO_URL="exp://$ip`:8081" `
    -e MAIT_MOBILE='9569061304' `
    -e ADMIN_USER=$AdminUser `
    -e ADMIN_PASSWORD=$AdminPassword `
    -e SECTION_COUNT='30'

Write-Host "Screenshots: $out" -ForegroundColor Green
