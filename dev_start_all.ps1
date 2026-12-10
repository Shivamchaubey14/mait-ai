# =======================================================================================
#  DEV LAUNCHER (this development PC only) -- backend + portal + mobile app
#
#   Portal + API -> http://<this-ip>:8010/          (API under /api/v1/)
#   Mobile       -> Expo dev server, scan the QR in its window with Expo Go
#
#  Uses a local venv OUTSIDE the project (D:\Dev\mait-venv), because backend\.venv was built
#  on the server and only runs there. Nothing here touches the server's start-https.ps1,
#  backend\.env or backend\.venv, so copying the folder to the server is unaffected.
#
#  Usage (from D:\mait-ai):   powershell -ExecutionPolicy Bypass -File .\dev_start_all.ps1
#  Stop:                      close the two windows it opens (or Ctrl+C in each).
# =======================================================================================

$ErrorActionPreference = 'Stop'
$root    = $PSScriptRoot
$backend = Join-Path $root 'backend'
$mobile  = Join-Path $root 'mobile'
$venv    = 'D:\Dev\mait-venv'
$py      = Join-Path $venv 'Scripts\python.exe'
$waitress = Join-Path $venv 'Scripts\waitress-serve.exe'
$port    = 8010

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "   MAIT AI -- DEV LAUNCHER" -ForegroundColor Yellow
Write-Host "==========================================" -ForegroundColor Cyan

# --- 1. Local venv (created once) --------------------------------------------------------
if (-not (Test-Path $py)) {
    Write-Host "[1/4] Creating local venv at $venv ..." -ForegroundColor Magenta
    python -m venv $venv
    & $py -m pip install -r (Join-Path $backend 'requirements\dev.txt')
} else {
    Write-Host "[1/4] Local venv found: $venv" -ForegroundColor Magenta
}

# --- 2. This PC's LAN address (the phone must reach it) ----------------------------------
$ip = Get-NetIPAddress -AddressFamily IPv4 |
      Where-Object { $_.IPAddress -like '192.168.*' } |
      Select-Object -First 1 -ExpandProperty IPAddress
if (-not $ip) {
    $ip = Get-NetIPAddress -AddressFamily IPv4 |
          Where-Object { $_.IPAddress -notlike '169.254*' -and $_.IPAddress -ne '127.0.0.1' } |
          Select-Object -First 1 -ExpandProperty IPAddress
}
Write-Host "      This PC: $ip"

# --- 3. Database migrations -----------------------------------------------------------------
Write-Host "[2/4] Applying database migrations ..." -ForegroundColor Magenta
$env:DJANGO_SETTINGS_MODULE = 'config.settings.dev'
Push-Location $backend
try {
    & $py manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw "migrate failed (is MySQL running and does the 'maitai' database exist?)" }
} finally {
    Pop-Location
}

# --- 4. Django (skipped if something already serves the port) -----------------------------
$busy = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    Write-Host "[3/4] Port $port already in use -- backend already running, not starting another." -ForegroundColor Yellow
} else {
    Write-Host "[3/4] Starting Django (waitress) on 0.0.0.0:$port ..." -ForegroundColor Magenta
    # No Redis on this PC: use an in-memory cache, or every login fails with a 500 (dev.py).
    $cacheEnv = ''
    if (-not (Get-NetTCPConnection -LocalPort 6379 -State Listen -ErrorAction SilentlyContinue)) {
        Write-Host "      Redis is not running -- using an in-memory cache for this session." -ForegroundColor DarkYellow
        $cacheEnv = "`$env:DEV_LOCMEM_CACHE='1'; "
    }
    $djangoCmd = "`$env:DJANGO_SETTINGS_MODULE='config.settings.dev'; $cacheEnv" + "Set-Location '$backend'; " +
                 "& '$waitress' --listen=0.0.0.0:$port --threads=12 config.wsgi:application"
    Start-Process powershell.exe -ArgumentList '-NoExit', '-NoProfile', '-Command', $djangoCmd
}

# --- 5. Expo (mobile) ------------------------------------------------------------------------
Write-Host "[4/4] Starting Expo (mobile) ..." -ForegroundColor Magenta
$apiUrl = "http://$ip`:$port/api/v1"
$expoCmd = "Set-Location '$mobile'; `$env:EXPO_PUBLIC_API_URL='$apiUrl'; npx expo start --lan --clear"
Start-Process powershell.exe -ArgumentList '-NoExit', '-NoProfile', '-Command', $expoCmd

Write-Host ""
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "DEV SERVERS STARTED" -ForegroundColor Green
Write-Host "  Portal : http://$ip`:$port/" -ForegroundColor Yellow
Write-Host "  API    : $apiUrl" -ForegroundColor Yellow
Write-Host "  Mobile : scan the QR code in the Expo window with Expo Go (same Wi-Fi)" -ForegroundColor Yellow
Write-Host "  Phone can't connect? Allow port $port once (Admin PowerShell):" -ForegroundColor DarkYellow
Write-Host "    New-NetFirewallRule -DisplayName 'Mait AI local $port' -Direction Inbound -Protocol TCP -LocalPort $port -Action Allow" -ForegroundColor DarkYellow
Write-Host "==========================================" -ForegroundColor Cyan
