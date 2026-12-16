# =======================================================================================
# Run Mait AI over HTTPS with the real domain name.
#
#   Public  -> https://mait-ai.shwetdharamilk.com:8001/         (portal)
#              https://mait-ai.shwetdharamilk.com:8001/api/v1/   (API, docs at /api/docs/)
#
# Three processes, as tabs in the shared "Shwetdhara" Windows Terminal window:
#
#   phone / browser ──https──▶  :8001  Caddy (TLS, wildcard *.shwetdharamilk.com)
#                                        │ reverse_proxy
#                                        ▼
#                               127.0.0.1:8010  Django (plain HTTP, loopback only)
#   phone (Expo Go) ──Metro QR──▶ Expo dev server, configured to use the HTTPS API above
#
# Django runs on 127.0.0.1:8010, not 8000: on this machine the Easy Indent app owns 8000.
# Only Caddy reaches Django, and Caddy terminates TLS, so the app is reachable ONLY as
# https and only through the domain (the cert is for *.shwetdharamilk.com).
#
# Requires Caddy (winget install CaddyServer.Caddy) and the certificates already copied to
# infra\caddy\certs\ (fullchain.crt + wildcard.shwetdharamilk.com.key). See docs/HANDOVER.md.
#
# Usage:   powershell -ExecutionPolicy Bypass -File .\start-https.ps1
# Stop:    close the two tabs it opens, or Ctrl+C in each.
# =======================================================================================

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

# --- Settings -------------------------------------------------------------------------
$Domain       = 'mait-ai.shwetdharamilk.com'   # the public host on the wildcard cert
$PublicIp     = '139.167.46.118'               # office public IP (FortiGate forwards 8001 here)
$HttpsPort    = 8001                            # public HTTPS port (FortiGate forwards this)
$DjangoPort   = 8010                            # internal loopback port for Django
$WindowName   = 'Shwetdhara'                    # shared Windows Terminal window

# Which host Caddy answers on (Caddyfile's MAIT_SITE).
#   ":$HttpsPort"        -> answers on the port for ANY host, so it works over the public IP
#                           NOW, before the subdomain's DNS exists. The wildcard cert is still
#                           served, so https://<ip>:8001 shows a name-mismatch warning you
#                           click through. This is the interim setting.
#   "$Domain`:$HttpsPort" -> answers only for the subdomain, with a fully trusted (no-warning)
#                           certificate. Switch to this line once mait-ai.shwetdharamilk.com
#                           resolves to $PublicIp in DNS. Nothing else changes.
$BindSite = "$Domain`:$HttpsPort"

$py       = Join-Path $root 'backend\.venv\Scripts\python.exe'
$waitress = Join-Path $root 'backend\.venv\Scripts\waitress-serve.exe'
$backend  = Join-Path $root 'backend'
$mobile   = Join-Path $root 'mobile'
$caddyDir = Join-Path $root 'infra\caddy'

# --- Preconditions --------------------------------------------------------------------
if (-not (Test-Path $py)) {
    Write-Error "venv not found at $py. Create it: python -m venv backend\.venv; backend\.venv\Scripts\python -m pip install -r backend\requirements\dev.txt"
    exit 1
}

if (-not (Test-Path $waitress)) {
    Write-Error "waitress not installed. Run: $py -m pip install -r backend\requirements\dev.txt  (it serves Django here instead of the dev runserver)."
    exit 1
}

if (-not (Test-Path (Join-Path $mobile 'node_modules\.bin\expo.cmd'))) {
    Write-Error "Expo dependencies not found in $mobile. Run npm install from the mobile directory."
    exit 1
}

# Resolve caddy: PATH first (after a shell restart), else the winget install location.
$caddyExe = (Get-Command caddy -ErrorAction SilentlyContinue).Source
if (-not $caddyExe) {
    $caddyExe = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter caddy.exe -ErrorAction SilentlyContinue |
                Select-Object -First 1 -ExpandProperty FullName
}
if (-not $caddyExe) {
    Write-Error "Caddy not found. Install it:  winget install CaddyServer.Caddy  (then open a new window)."
    exit 1
}

$cert = Join-Path $caddyDir 'certs\fullchain.crt'
$key  = Join-Path $caddyDir 'certs\wildcard.shwetdharamilk.com.key'
if (-not ((Test-Path $cert) -and (Test-Path $key))) {
    Write-Error "Certificate or key missing in $caddyDir\certs\. Copy them from the HTTPS kit (see docs/HANDOVER.md)."
    exit 1
}

Write-Host "Caddy    : $caddyExe"
Write-Host "Bind     : $BindSite  (upstream 127.0.0.1:$DjangoPort)"
if ($BindSite -like ':*') {
    Write-Host "Public   : https://$PublicIp`:$HttpsPort/  (portal + /api/v1/) — over the forwarded IP" -ForegroundColor Yellow
    Write-Host "           Browser shows a cert name-mismatch warning until the subdomain DNS is live." -ForegroundColor DarkYellow
} else {
    Write-Host "Public   : https://$Domain`:$HttpsPort/  (portal + /api/v1/) — trusted cert" -ForegroundColor Yellow
}
Write-Host "Internal : Django on 127.0.0.1:$DjangoPort (loopback only)"

# --- OTP mode banner ------------------------------------------------------------------
# Read straight from backend\.env (the one file Django loads), so what is printed here is what
# sign-ins will actually do rather than a guess. Commented lines (starting with #) are ignored,
# so a disabled provider line is not mistaken for the live one.
$otpProvider = 'console'
$otpFixed = ''
$envFile = Join-Path $backend '.env'
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*SMS_GATEWAY_PROVIDER\s*=\s*(.+?)\s*$') { $otpProvider = $Matches[1] }
        if ($line -match '^\s*DEV_FIXED_OTP_NUMBERS\s*=\s*(.+?)\s*$') { $otpFixed = $Matches[1] }
    }
}
if ($otpFixed -eq '*') {
    Write-Host "OTP mode : FIXED 123456 for ALL numbers (no SMS sent) -- temporary demo/outage mode." -ForegroundColor Yellow
    Write-Host "           To go back to real SMS: in backend\.env set DEV_FIXED_OTP_NUMBERS=9999999999" -ForegroundColor DarkYellow
    Write-Host "           and SMS_GATEWAY_PROVIDER=smsfortius, then run start_all again." -ForegroundColor DarkYellow
} elseif ($otpProvider -eq 'smsfortius') {
    Write-Host "OTP mode : live SMS via smsfortius (real six-digit codes)." -ForegroundColor Green
} else {
    Write-Host "OTP mode : console ($otpProvider) -- codes print in the Mait Django tab, no SMS." -ForegroundColor Yellow
}

# --- Bring the server up to date with the code in this folder ------------------------
# This folder is updated by pasting a newer copy over it. Before Django starts, make the
# Python packages and the database match the new code, so a paste is all an update needs.
#   1. packages: reinstalled only when backend\requirements changed since the last start
#   2. database: if the new code has migrations the database lacks, back the database up to
#      D:\mait-ai-backups first, then apply them
function Invoke-Checked([string]$what, [scriptblock]$cmd) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { Write-Error "$what failed (exit code $LASTEXITCODE). Django was not started."; exit 1 }
}
$env:DJANGO_SETTINGS_MODULE = 'config.settings.dev'
Push-Location $backend
try {
    $reqFiles = Get-ChildItem (Join-Path $backend 'requirements') -Filter *.txt | Sort-Object Name
    $reqHash = ($reqFiles | ForEach-Object { (Get-FileHash $_.FullName -Algorithm SHA256).Hash }) -join ''
    $stamp = Join-Path $backend '.venv\requirements.sha256'
    if (-not (Test-Path $stamp) -or (Get-Content $stamp -Raw).Trim() -ne $reqHash) {
        Write-Host "Packages : requirements changed -- installing (needs internet, once)..." -ForegroundColor Magenta
        Invoke-Checked 'Installing Python packages' { & $py -m pip install --disable-pip-version-check -q -r requirements\dev.txt }
        Set-Content -Path $stamp -Value $reqHash -Encoding ascii
    }

    cmd.exe /c "`"$py`" manage.py migrate --check >nul 2>&1"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Database : the new code has database changes -- backing up, then applying them." -ForegroundColor Magenta
        $dbLine = Get-Content $envFile | Where-Object { $_ -match '^\s*DATABASE_URL\s*=' } | Select-Object -First 1
        if ($dbLine -match 'mysql://([^:]+):([^@]*)@([^:/]+)(?::(\d+))?/([^?\s]+)') {
            $dbUser = [uri]::UnescapeDataString($Matches[1]); $dbPass = [uri]::UnescapeDataString($Matches[2])
            $dbHost = $Matches[3]; $dbPort = if ($Matches[4]) { $Matches[4] } else { '3306' }; $dbName = $Matches[5]
            $dumpExe = (Get-Command mysqldump -ErrorAction SilentlyContinue).Source
            if (-not $dumpExe) {
                $dumpExe = Get-ChildItem 'C:\Program Files\MySQL' -Recurse -Filter mysqldump.exe -ErrorAction SilentlyContinue |
                           Select-Object -First 1 -ExpandProperty FullName
            }
            if (-not $dumpExe) { Write-Error 'mysqldump not found, so the database cannot be backed up before the update. Django was not started.'; exit 1 }
            New-Item -ItemType Directory -Force 'D:\mait-ai-backups' | Out-Null
            $dumpFile = "D:\mait-ai-backups\before-update-$(Get-Date -Format 'yyyyMMdd-HHmmss').sql"
            $env:MYSQL_PWD = $dbPass
            try {
                Invoke-Checked 'Database backup' { & $dumpExe "--host=$dbHost" "--port=$dbPort" "--user=$dbUser" '--single-transaction' '--routines' '--default-character-set=utf8mb4' "--result-file=$dumpFile" $dbName }
            } finally { Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue }
            Write-Host "           backup: $dumpFile"
        } else {
            Write-Error 'DATABASE_URL in backend\.env is not a mysql:// URL, so it cannot be backed up. Django was not started.'; exit 1
        }
        Invoke-Checked 'Applying database changes' { & $py manage.py migrate --noinput }
        Write-Host "Database : up to date." -ForegroundColor Green
    } else {
        Write-Host "Database : up to date."
    }
} finally { Pop-Location }

# --- Tabs -----------------------------------------------------------------------------
# Tab 1: Django, served by waitress (loopback only). waitress rather than `runserver`: it has a
# real connection queue and a thread pool, so a burst of simultaneous sign-ins is handled instead
# of dropping connections — which is one cause of "Mait AI is not answering" on the login screen.
# Pinned to dev settings on purpose: wsgi.py defaults to production, under which Django stops
# serving the portal and /media (both gated on DEBUG). --threads carries the concurrent requests;
# a thread per connection, each taking at most one pooled DB connection (CONN_MAX_AGE=60).
# NOTE: no space before `&&` on purpose — `set X=val && ...` captures the space into the value,
# so Django would try to import the settings module "config.settings.dev " (trailing space) and
# fail to start, leaving Caddy with no upstream. `set X=val&& ...` keeps the value clean.
$django = "set DJANGO_SETTINGS_MODULE=config.settings.dev&& $waitress --listen=127.0.0.1:$DjangoPort --threads=12 config.wsgi:application"
$apiTab = "new-tab --title `"Mait Django  [127.0.0.1:$DjangoPort waitress]`" cmd /k `"cd /d $backend && $django`""

# Tab 2: Caddy — run FROM infra\caddy so the relative cert/log paths in the Caddyfile
# resolve. MAIT_SITE picks the bind host (see $BindSite above); MAIT_UPSTREAM points it at
# our Django port. Both override the Caddyfile defaults.
$caddyCmd = "cd /d $caddyDir && set MAIT_SITE=$BindSite && set MAIT_UPSTREAM=127.0.0.1:$DjangoPort && `"$caddyExe`" run"
$caddyTab = "new-tab --title `"Mait Caddy  [:$HttpsPort https]`" cmd /k `"$caddyCmd`""

# Tab 3: Expo. An explicit API URL is essential here: without it Expo Go follows the
# packager host to port 8000, which belongs to Easy Indent on this machine, not Mait AI.
$apiUrl = "https://$Domain`:$HttpsPort/api/v1"
$expoCmd = "cd /d $mobile && set EXPO_PUBLIC_API_URL=$apiUrl && npm.cmd start -- --lan"
$expoTab = "new-tab --title `"Mait Mobile  [Expo]`" cmd /k `"$expoCmd`""

Start-Process wt.exe -ArgumentList "-w $WindowName $apiTab ; $caddyTab ; $expoTab"

Write-Host ""
Write-Host "Started Django, Caddy, and Expo as tabs in the '$WindowName' Windows Terminal window."
Write-Host "Mobile: scan the QR code in the Mait Mobile tab with Expo Go; API: $apiUrl" -ForegroundColor Yellow
if ($BindSite -like ':*') {
    Write-Host "Verify on this machine (-k accepts the IP name-mismatch, connection is still TLS):"
    Write-Host "  curl.exe -k https://127.0.0.1:$HttpsPort/api/v1/health/"
} else {
    Write-Host "Verify on this machine (forces the domain to resolve locally):"
    Write-Host "  curl.exe --resolve $Domain`:$HttpsPort`:127.0.0.1 https://$Domain`:$HttpsPort/api/v1/health/"
}
