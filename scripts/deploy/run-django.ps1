# =======================================================================================
# Serve the LIVE Mait AI backend (Django under waitress) from the live checkout.
#
# Run by the "MaitAI-Live-Django" scheduled task (see setup-live-server.ps1), never by hand in
# normal use: the task outlives the deploy job that restarts it, and the CI runner would kill a
# process it had started itself when the job ends.
#
# Same serving mode as start-https.ps1 has always used: waitress on loopback, dev settings
# (the portal and /media are served by Django under DEBUG), Caddy in front for TLS.
# Output is appended to a log outside the checkout, so a deploy never loses it.
# =======================================================================================
param(
    [string]$LiveDir = 'D:\mait-ai-live',
    [int]$Port = 8010,
    [string]$LogDir = 'D:\mait-ai-live-logs'
)

$ErrorActionPreference = 'Stop'
$backend = Join-Path $LiveDir 'backend'
$waitress = Join-Path $backend '.venv\Scripts\waitress-serve.exe'
New-Item -ItemType Directory -Force $LogDir | Out-Null
$log = Join-Path $LogDir "django-$Port.log"

Set-Location $backend
$env:DJANGO_SETTINGS_MODULE = 'config.settings.dev'
$env:PYTHONUNBUFFERED = '1'
"`n===== $(Get-Date -Format s)  starting waitress on 127.0.0.1:$Port from $LiveDir ($(git -C $LiveDir rev-parse --short HEAD)) =====" |
    Out-File -Append -Encoding utf8 $log
# cmd does the redirection so waitress's stderr (where it logs) lands in the file as plain text.
cmd.exe /c "`"$waitress`" --listen=127.0.0.1:$Port --threads=12 config.wsgi:application >> `"$log`" 2>&1"
